"""Compare source selection using saved CuraLoc replies and read-only snapshots."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments/012-curaloc/code'))

from run import PATHS, RSS_LIMIT, RUNS, Transport, append, issue_batch, load_gold, memguard, rows, save
from curaloc import InvalidOutput, Repository, evidence_order, final_prompt, json_object, ranked_files
from pool import _is_test_path

SOURCE = '20261116T003720-siliconflow-lite300'
EXPERIMENT = '013-curaloc-evidence'
CACHE = ROOT / 'runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz'


def stable_rows(path):
    return [json.loads(line) for line in path.read_bytes().split(b'\n')[:-1] if line.strip()]


def key(repo, sid):
    symbol = repo.symbols[sid]
    return symbol.path, symbol.name


def replay(iid, repo, issue, cached, original, requests, estimator):
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    admitted = repo.admit(paths)
    plan = json_object(requests[iid, 'plan']['text'])
    order, starts, assessments = evidence_order(repo, plan, admitted)
    fits = lambda text: estimator.fits('rank', text)
    render = lambda sids: final_prompt(issue, repo, plan, sids, starts, assessments, fits)
    is_function = lambda sid: repo.symbols[sid].kind in ('function', 'method')
    keys = lambda sids: [list(key(repo, sid)) for sid in sids if is_function(sid)]
    base_prompt, shown = render(order)
    if (sha256(base_prompt.encode()).hexdigest() != requests[iid, 'rank']['prompt_sha256']
            or keys(shown) != original['visible_functions'] or keys(admitted) != original['admitted_functions']):
        raise ValueError(f'Historical source replay differs for {iid}')

    eligible = {sid for sid in admitted if is_function(sid) and not _is_test_path(repo.symbols[sid].path)}
    by_key = {}
    for sid in sorted(eligible):
        by_key.setdefault(key(repo, sid), sid)
    bm25 = [by_key[k] for entry in cached['pool'] if (k := (entry['path'], entry['qname'])) in by_key]
    bm25 = list(dict.fromkeys(bm25))
    rank = {sid: i for i, sid in enumerate(bm25)}
    assess_key = lambda sid: (-assessments.get(sid, {}).get('score', 0), rank.get(sid, len(rank)), sid)
    assessed = sorted(eligible & assessments.keys(), key=assess_key)
    links = Counter()
    for sid in shown:
        neighbors = repo.calls[sid] | repo.called_by[sid] | repo.overrides[sid] | repo.overridden_by[sid]
        links.update(neighbors & eligible)
    linked = sorted(links, key=lambda sid: (-links[sid], *assess_key(sid)))
    present = {key(repo, sid) for sid in shown}

    def novel(sids):
        fresh = {}
        for sid in sids:
            if key(repo, sid) not in present:
                fresh.setdefault(key(repo, sid), sid)
        return list(fresh.values())

    bm25, assessed, linked = map(novel, (bm25, assessed, linked))
    # Prefer one BM25 candidate and one distinct graph neighbor.
    first_keys = {key(repo, sid) for sid in bm25[:1]}
    neighbor = next((sid for sid in linked if key(repo, sid) not in first_keys), None)
    mixed = [*bm25[:1], neighbor] if neighbor is not None else bm25[:2]

    trial = {'original': (base_prompt, shown)}
    test_free = [sid for sid in shown if not _is_test_path(repo.symbols[sid].path)]
    removed = len(shown) - len(test_free)
    trial['filter_tests'] = trial['original']
    if removed:
        try:
            trial['filter_tests'] = render([*test_free, *bm25[:removed]])
        except InvalidOutput:
            # A test-only plan may have no usable BM25 replacement in the admitted pool.
            pass
    for name, candidates in [('bm25_plus2', bm25), ('assessment_plus2', assessed),
                             ('graph_plus2', linked), ('mixed_plus2', mixed), ('bm25_plus4', bm25)]:
        count = 4 if name == 'bm25_plus4' else 2
        trial[name] = render([*shown, *candidates[:count]])
    replaced = min(2, len(bm25), max(0, len(shown) - 1))
    trial['bm25_replace2'] = render([*shown[:len(shown) - replaced], *bm25[:replaced]])

    # Keep the original evidence intact. Store compact entries separately from source windows.
    compact = []
    compact_prompt = base_prompt
    for sid in bm25[:4]:
        symbol = repo.symbols[sid]
        calls = ', '.join(sorted(set(repo.raw_calls.get(sid, ()))))
        entry = f'\n\nSID {sid} {symbol.path}:{symbol.name}{symbol.signature}\nCalled names: {calls}'
        if fits(compact_prompt + entry):
            compact_prompt += entry
            compact.append(sid)
    return {'iid': iid, 'ranked': original['functions'], 'admitted': keys(admitted),
            'truncated': len(shown) < len(order),
            'arms': {name: {'source': keys(sids), 'blocks': len(sids), 'input_estimate': estimator.estimate(prompt)}
                     for name, (prompt, sids) in trial.items()},
            'compact': {'symbols': keys(compact), 'input_estimate': estimator.estimate(compact_prompt)}}


def summarize(records):
    gold = load_gold(records)
    targets = {iid: gold[iid].key_set() for iid in records if iid in gold and gold[iid].function_level}
    original_full = {iid for iid, g in targets.items() if g <= set(map(tuple, records[iid]['arms']['original']['source']))}

    def rollup(key_fn):
        hits = {iid: len(g & set(map(tuple, key_fn(records[iid])))) for iid, g in targets.items()}
        full = {iid for iid, n in hits.items() if n == len(targets[iid])}
        return {'complete': len(full), 'targets': sum(hits.values()), 'gained': len(full - original_full),
                'lost': len(original_full - full), 'complete_multi': sum(len(targets[iid]) > 1 for iid in full)}

    pool_only = {}
    with gzip.open(CACHE, 'rt', encoding='utf-8') as stream:
        for cached in map(json.loads, stream):
            iid = cached['iid']
            if iid not in targets:
                continue
            row = records[iid]
            allowed = {tuple(pair) for pair in row['admitted'] if not _is_test_path(pair[0])}
            ranked = ((entry['path'], entry['qname']) for entry in cached['pool'])
            k = row['arms']['original']['blocks']
            pool_only[iid] = list(dict.fromkeys(pair for pair in ranked if pair in allowed))[:k]

    return {'rows': len(records), 'function_tasks': len(targets), 'multi_tasks': sum(len(g) > 1 for g in targets.values()),
            'function_targets': sum(map(len, targets.values())), 'new_requests': 0,
            'historical_ranked': rollup(lambda row: row['ranked']),
            'admitted': rollup(lambda row: row['admitted']), 'truncated': sum(row['truncated'] for row in records.values()),
            'bm25_only_at_original_block_count_before_context': rollup(lambda row: pool_only[row['iid']]),
            'arms': {name: {**rollup(lambda row: row['arms'][name]['source']),
                            'median_input_estimate': statistics.median(row['arms'][name]['input_estimate'] for row in records.values()),
                            'median_added_input_estimate': statistics.median(row['arms'][name]['input_estimate'] - row['arms']['original']['input_estimate'] for row in records.values()),
                            'median_blocks': statistics.median(row['arms'][name]['blocks'] for row in records.values())}
                     for name in next(iter(records.values()))['arms']},
            'compact': {**rollup(lambda row: row['arms']['original']['source'] + row['compact']['symbols']),
                        'median_added_input_estimate': statistics.median(row['compact']['input_estimate'] - row['arms']['original']['input_estimate'] for row in records.values())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    parser.add_argument('--checkpoint-count', type=int)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    memguard.watch(limit_mb=RSS_LIMIT)
    source = RUNS / SOURCE
    out = ROOT / 'runs' / EXPERIMENT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    original = {r['iid']: r for r in stable_rows(source / 'rows.jsonl') if r['outcome'] == 'ok'}
    context = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))['context_estimate']
    if not manifest.exists():
        save(manifest, {'source': SOURCE, 'iids': list(original), 'context_estimate': context, 'new_requests': 0})
    spec = json.loads(manifest.read_text(encoding='utf-8'))
    if spec['source'] != SOURCE or spec['context_estimate'] != context:
        raise ValueError('Frozen source run differs')
    if args.checkpoint_count is not None:
        count = args.checkpoint_count
        saved = stable_rows(out / 'rows.jsonl')[:count]
        records = {row['iid']: row for row in saved}
        if count < 1 or len(records) != count or not records.keys() <= set(spec['iids']):
            raise ValueError('Expected an available, unique prefix of the frozen cohort')
        checkpoint = out.with_name(f'{out.name}-checkpoint{count}')
        checkpoint.mkdir()
        save(checkpoint / 'manifest.json', {**spec, 'iids': list(records), 'parent_run': out.name})
        for row in saved:
            append(checkpoint / 'rows.jsonl', row)
        save(checkpoint / 'summary.json', summarize(records))
        return
    requests = {(r['iid'], r['stage']): r for r in stable_rows(source / 'requests.jsonl') if r['status'] == 'ok'}
    issues, snapshots = issue_batch(spec['iids'])
    with gzip.open(CACHE, 'rt', encoding='utf-8') as stream:
        cache = {r['iid']: r for r in map(json.loads, stream) if r['iid'] in issues}
    estimator = Transport(out, context, 0, None, full=True)
    records = {r['iid']: r for r in rows(out / 'rows.jsonl')}
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for iid, issue in issues.items():
            if iid in records:
                continue
            snapshot = snapshots[iid]
            if cache[iid]['snapshot_id'] != snapshot:
                raise ValueError(f'BM25 snapshot differs for {iid}')
            repo = Repository(connection, snapshot, issue['repo'], issue['base_commit'])
            try:
                result = replay(iid, repo, issue['problem_statement'], cache[iid], original[iid], requests, estimator)
                append(out / 'rows.jsonl', result)
                records[iid] = result
            finally:
                del repo
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if len(records) % 25 == 0 or len(records) == len(issues):
                print(f'{len(records)}/{len(issues)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    if set(records) != set(issues):
        raise ValueError('Replay checkpoint does not match the frozen cohort')
    save(out / 'summary.json', summarize(records))


if __name__ == '__main__':
    main()
