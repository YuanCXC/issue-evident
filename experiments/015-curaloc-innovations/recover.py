"""Replay file feedback and candidate reopening from explicit planner references."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import re

from frozen import (PATHS, RSS_LIMIT, array, append, issue_batch, json_object, lite_ids,
                    load_gold, memguard, paired, rows, save)
from pool import _is_test_path


QUALIFIED = re.compile(r'(?<![\w.])(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*(?![\w.])')
PATH_REFERENCE = re.compile(r'(?<![\w/.])(?:[\w.-]+/)*[\w.-]+\.py(?![\w/.])')


def plan_text(plan):
    chunks = [text for text in array(plan.get('hypotheses')) if isinstance(text, str)]
    for name, key in [('assessments', 'reason'), ('starts', 'hypothesis')]:
        chunks.extend(item[key] for item in array(plan.get(name))
                      if isinstance(item, dict) and isinstance(item.get(key), str))
    return '\n'.join(dict.fromkeys(chunks))


def exact_symbols(text, index):
    support = Counter()
    for reference in QUALIFIED.findall(text):
        parts = reference.split('.')
        for cut in range(len(parts) - 1):
            matches = index.get('.'.join(parts[cut:]), ())
            if len(matches) == 1:
                support[next(iter(matches))] += 1
                break
            if matches:
                break
    return support


def variant(base, cache_row, issue, plan):
    scope = base['scoped_files'][:10]
    present = set(map(tuple, base['admitted_functions']))
    cached = list(dict.fromkeys((row['path'], row['qname']) for row in cache_row['pool']
                                if row['path'].endswith('.py') and not _is_test_path(row['path'])))
    position = {key: i for i, key in enumerate(cached)}
    index = defaultdict(set)
    for key in present | set(cached):
        if '.' in key[1]:
            index[key[1]].add(key)
    planning = plan_text(plan)
    issue_symbols, plan_symbols = (exact_symbols(text, index) for text in (issue, planning))
    eligible = [key for key in cached if key[0] in scope[3:] and key not in present]

    def rerank(available, support):
        return sorted(available, key=lambda key: (-support[key], position[key]))

    pool = {'bm25': eligible[:2], 'issue_reference': rerank(eligible, issue_symbols)[:2],
            'plan_reference': rerank(eligible, plan_symbols)[:2]}
    head = scope[:8]
    files = list(dict.fromkeys(path for path in [*cache_row['s0_paths'], *scope[8:]]
                              if path not in head and path.endswith('.py') and not _is_test_path(path)))
    file_position = {path: i for i, path in enumerate(files)}
    file_references = Counter(PATH_REFERENCE.findall(planning))
    for (path, _), count in plan_symbols.items():
        file_references[path] += count
    promoted = sorted(files, key=lambda path: (-file_references[path], file_position[path]))
    return {'iid': base['iid'], 'pool_extra': pool,
            'files': {'bm25': [*head, *files[:2]], 'plan_reference': [*head, *promoted[:2]]},
            'supported_pool_candidates': sum(bool(plan_symbols[key]) for key in eligible),
            'supported_outside_files': sum(path not in scope and bool(file_references[path]) for path in files)}


def summarize(records, gold, baseline):
    result = {'tasks': len(records), 'new_model_calls': 0}
    for kind, value in [('pool_extra', 'candidates'), ('files', 'files')]:
        gains = {}
        for arm in next(iter(records.values()))[kind]:
            hits, complete, wins, losses, changes = 0, 0, 0, 0, 0
            for iid, row in records.items():
                current, control = row[kind][arm], row[kind]['bm25']
                changes += current != control
                if value == 'files':
                    exact, chosen, base = set(gold[iid].gold_files), set(current), set(control)
                else:
                    if not gold[iid].m:
                        continue
                    admitted = set(map(tuple, baseline[iid]['admitted_functions']))
                    exact = gold[iid].key_set()
                    chosen, base = admitted | set(map(tuple, current)), admitted | set(map(tuple, control))
                n, ref = len(exact & chosen), len(exact & base)
                hits += n
                complete += n == len(exact)
                wins += n > ref
                losses += n < ref
            gains[arm] = {'targets': hits, 'complete': complete, 'wins': wins, 'losses': losses, 'changed': changes}
        result[value] = gains
    return {**result, **{key: sum(bool(row[key]) for row in records.values())
                        for key in ('supported_pool_candidates', 'supported_outside_files')}}


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    _, baseline, requests = paired.source_data()
    iids = lite_ids()
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cache = {row['iid']: row for row in map(json.loads, stream) if row['iid'] in issues}
    if set(iids) != baseline.keys() or any(cache[iid]['snapshot_id'] != snapshots[iid] for iid in iids):
        raise ValueError('Expected aligned Lite 300 artifacts')
    out = PATHS.runs / '015-curaloc-innovations' / run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    spec = {'iids': iids, 'source': paired.SOURCE, 'file_slots': 10, 'candidate_slots': 2, 'new_model_calls': 0}
    if manifest.exists() and spec != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Saved run configuration differs')
    if not manifest.exists():
        save(manifest, spec)
    records = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    if not records.keys() <= set(iids):
        raise ValueError('Saved rows contain unexpected instances')
    for iid in iids:
        if iid in records:
            continue
        plan = json_object(requests[iid, 'plan']['text'])
        row = variant(baseline[iid], cache[iid], issues[iid]['problem_statement'], plan)
        append(out / 'rows.jsonl', row)
        records[iid] = row
        memguard.check(RSS_LIMIT, iid)
        if len(records) % 50 == 0:
            print(f'{len(records)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    save(out / 'summary.json', summarize(records, load_gold(iids), baseline))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
