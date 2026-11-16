"""File retrieval, candidate fusion, and rank-only controls from frozen CuraLoc artifacts."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'experiments/012-curaloc/code'))

from run import KS, PATHS, RSS_LIMIT, aggregate_ranked, append, evaluate_ranked, issue_batch, lite_ids, load_gold, memguard, rows, save
from curaloc import PERSPECTIVES, array, json_object
from multiquery import rank_by_bm25, rrf_merge, split_queries
from pool import BM25, _is_test_path, tokenize_text


spec = spec_from_file_location('curaloc_evidence', ROOT / 'experiments/013-curaloc-evidence/run.py')
paired = module_from_spec(spec)
spec.loader.exec_module(paired)
FILE_ARMS = ('original', 'bm25_tail', 'whole_issue', 'multiquery', 'uncertainty')
POOL_ARMS = ('fulltext_bm25', 'whole_issue', 'multiquery')
RANK_ARMS = ('original', 'responsibility', 'file_prior', 'joint')
OWNER_ROLES = {'behavior_definer', 'invariant_enforcer', 'concrete_owner', 'base_contract'}
PATH_ROLES = {'entry_point', 'dispatcher', 'state_provider', 'companion'}
FILE_WINDOW = 10
POOL_WINDOW = 20


def lexical_rank(docs, issue, count):
    if not docs:
        return [], []
    metadata = [{'path': key[0], 'qname': key[1]} for key, _ in docs]
    counts = [Counter(tokens) for _, tokens in docs]
    bm25 = BM25(counts, [sum(counter.values()) for counter in counts])
    whole = rank_by_bm25(metadata, bm25, tokenize_text, issue, top=count)
    lists = [rank_by_bm25(metadata, bm25, tokenize_text, part, top=count) for _, part in split_queries(issue)]
    merged = rrf_merge(lists, top=count) if any(lists) else whole
    return whole, merged


def build_file_window(base, cache, issue, votes):
    original = base['scoped_files'][:FILE_WINDOW]
    head = original[:FILE_WINDOW - 2]
    ranked_paths = list(dict.fromkeys([*cache['s0_paths'], *original[FILE_WINDOW - 2:]]))
    ranked_paths = [path for path in ranked_paths if path not in head and path.endswith('.py') and not _is_test_path(path)]
    by_path = {path: tokenize_text(path) * 3 for path in ranked_paths}
    for entry in cache['pool']:
        if entry['path'] in by_path:
            by_path[entry['path']].extend(tokenize_text(entry['qname']))
    docs = [((path, ''), tokens) for path, tokens in by_path.items() if tokens]
    whole, merged = lexical_rank(docs, issue, len(docs))
    support = Counter(path for facet in PERSPECTIVES for path in {
        vote.get('path') for vote in array(votes.get(facet)) if isinstance(vote, dict) and isinstance(vote.get('path'), str)})
    # High uncertainty means low independent agreement over the three top files.
    uncertainty = 9 - sum(support[path] for path in original[:3])
    files = {'original': original, 'bm25_tail': [*head, *ranked_paths[:2]],
             'whole_issue': [*head, *[path for path, _ in whole[:2]]],
             'multiquery': [*head, *[path for path, _ in merged[:2]]]}
    supplements = [path for path in ranked_paths if path not in original]
    return files, uncertainty, supplements


def candidate_windows(base, cache, issue):
    allowed = set(map(tuple, base['admitted_functions']))
    candidates = list(dict.fromkeys((entry['path'], entry['qname']) for entry in cache['pool']
                                   if (entry['path'], entry['qname']) in allowed and not _is_test_path(entry['path'])))
    docs = [(key, tokenize_text(key[0]) + tokenize_text(key[1]) * 3) for key in candidates]
    whole, merged = lexical_rank(docs, issue, POOL_WINDOW)
    return dict(zip(POOL_ARMS, (candidates[:POOL_WINDOW], whole, merged)))


def re_rank(base, plan):
    final = base['locations']
    positions = {loc['sid']: rank for rank, loc in enumerate(final, 1)}
    prior = {path: rank for rank, path in enumerate(base['scoped_files'], 1)}
    roles = {entry['sid']: entry.get('role') for entry in array(plan.get('assessments'))
             if isinstance(entry, dict) and type(entry.get('sid')) is int and isinstance(entry.get('role'), str)}

    def rank(use_role, use_file):
        def score(location):
            sid = location['sid']
            role = roles.get(sid)
            position = positions[sid]
            role_bonus = 0.035 if role in OWNER_ROLES else -0.035 if role in PATH_ROLES else 0
            file_bonus = 0.12 / (1 + prior.get(location['path'], 12))
            return -(1 / (position + 2) + use_role * role_bonus + use_file * file_bonus), position

        order = sorted(final, key=score)
        return {'functions': [(loc['path'], loc['name']) for loc in order if loc['kind'] in ('method', 'function')],
                'files': list(dict.fromkeys(loc['path'] for loc in order))}

    ranks = {arm: rank(*flags) for arm, flags in zip(RANK_ARMS, [(0, 0), (1, 0), (0, 1), (1, 1)])}
    if [list(key) for key in ranks['original']['functions']] != base['functions'] or ranks['original']['files'] != base['files']:
        raise ValueError(f'Locations do not reproduce original order for {base["iid"]}')
    return ranks


def summarize(records, gold):
    def matched(name, view, key):
        return [len(key(gold[iid]) & view(row[name])) for iid, row in records.items()]

    files, candidates, ranking = {}, {}, {}
    for arm in FILE_ARMS:
        hits = matched(arm, set, lambda item: set(item.gold_files))
        files[arm] = {'targets': sum(hits), 'hits': sum(n > 0 for n in hits),
                      'complete': sum(n == len(gold[iid].gold_files) for n, iid in zip(hits, records)),
                      'file_slots': sum(len(row[arm]) for row in records.values())}
    for arm in POOL_ARMS:
        hits = [len(gold[iid].key_set() & set(map(tuple, row['pool'][arm]))) for iid, row in records.items()]
        candidates[arm] = {'targets': sum(hits), 'complete': sum(bool(gold[iid].m) and n == gold[iid].m
                                                               for n, iid in zip(hits, records))}
    for arm in RANK_ARMS:
        evals = [evaluate_ranked(row['ranks'][arm]['functions'], gold[iid].targets, ks=KS, iid=iid)
                 for iid, row in records.items()]
        ranking[arm] = {'functions': aggregate_ranked(evals, ks=KS),
                        'file_mrr': statistics.mean(next((1 / rank for rank, p in enumerate(row['ranks'][arm]['files'], 1)
                                                         if p in gold[iid].gold_files), 0) for iid, row in records.items())}
    return {'tasks': len(records), 'new_model_calls': 0, 'files': files, 'candidate_top20': candidates, 'ranking': ranking}


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    _, baseline, requests = paired.source_data()
    iids = lite_ids()
    issues, _ = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cache = {row['iid']: row for row in map(json.loads, stream)}
    if set(iids) != baseline.keys() or set(iids) != cache.keys():
        raise ValueError('Expected complete, aligned frozen batches')
    out = PATHS.runs / '015-curaloc-innovations' / run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    frozen = {'source': paired.SOURCE, 'iids': iids, 'file_window': FILE_WINDOW, 'candidate_window': POOL_WINDOW,
              'file_arms': list(FILE_ARMS), 'pool_arms': list(POOL_ARMS), 'rank_arms': list(RANK_ARMS), 'model_calls': 0}
    if manifest.exists() and json.loads(manifest.read_text(encoding='utf-8')) != frozen:
        raise ValueError('Saved frozen controls differ from current run')
    if not manifest.exists():
        save(manifest, frozen)
    windows = {}
    for iid in iids:
        votes = json_object(requests[iid, 'files']['text'])
        windows[iid] = build_file_window(baseline[iid], cache[iid], issues[iid]['problem_statement'], votes)
    priority = sorted(iids, key=lambda iid: (-windows[iid][1], iid))
    # Shift two new slots toward low-agreement issues. Keep the cohort's total budget exactly unchanged.
    widened = [iid for iid in priority[:len(iids) // 4] if len(windows[iid][2]) >= 2]
    narrowed = [iid for iid in reversed(priority[-len(iids) // 4:]) if len(windows[iid][0]['original']) >= FILE_WINDOW]
    transfers = min(len(widened), len(narrowed))
    wide, narrow = set(widened[:transfers]), set(narrowed[:transfers])
    records = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    if not records.keys() <= set(iids):
        raise ValueError('Unexpected saved task')
    for iid in iids:
        if iid in records:
            continue
        base, cached = baseline[iid], cache[iid]
        files, uncertainty, supplements = windows[iid]
        files['uncertainty'] = ([*files['original'], *supplements[:2]] if iid in wide
                                else files['original'][:8] if iid in narrow else files['original'])
        windows20 = candidate_windows(base, cached, issues[iid]['problem_statement'])
        ranks = re_rank(base, json_object(requests[iid, 'plan']['text']))
        record = {'iid': iid, **files, 'pool': windows20, 'ranks': ranks, 'uncertainty_score': uncertainty}
        append(out / 'rows.jsonl', record)
        records[iid] = record
        memguard.check(RSS_LIMIT, iid)
        if len(records) % 50 == 0:
            print(f'{len(records)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    save(out / 'summary.json', {**summarize(records, load_gold(iids)), 'widened_and_narrowed': transfers})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
