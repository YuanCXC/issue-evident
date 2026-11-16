"""Evaluate dynamic window budgets and repository-held-out confidence calibration."""
from __future__ import annotations

import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import statistics

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss

from frozen import (FILE_WINDOW, PATHS, POOL_WINDOW, RSS_LIMIT, array, append, issue_batch, json_object,
                    lite_ids, load_gold, memguard, paired, rows, save, split_queries, tokenize_text)
from mechanisms import terms
from pool import _is_test_path


def window_offers(base, cache, issue):
    head = base['scoped_files'][:FILE_WINDOW - 2]
    candidates = list(dict.fromkeys([*base['scoped_files'][FILE_WINDOW - 2:], *cache['s0_paths']]))
    candidates = [path for path in candidates if path not in head and path.endswith('.py') and not _is_test_path(path)]
    docs = {path: terms(path) for path in [*head, *candidates]}
    for row in cache['pool']:
        if row['path'] in docs:
            docs[row['path']].update(terms(row['qname']))

    question = set().union(*(terms(query) for _, query in split_queries(issue)))
    covered = set().union(*(docs[path] for path in head))
    position = {path: idx for idx, path in enumerate(candidates)}
    offers = []
    for _ in range(min(4, len(candidates))):
        def utility(path):
            novelty = len((docs[path] & question) - covered) / max(1, len(question))
            return novelty, 1 / (1 + position[path])

        path = max(candidates, key=utility)
        novelty, prior = utility(path)
        offers.append((path, novelty + 0.01 * prior))
        candidates.remove(path)
        covered.update(docs[path])
    return head, offers


def adaptive_windows(windows):
    # Every issue retains its base head. That leaves exactly the fixed control's number of extra slots.
    fixed_count = sum(min(2, len(offers)) for _, offers in windows.values())
    extras = {iid: [] for iid in windows}
    ordered = sorted(((-score, iid, index, path) for iid, (_, offers) in windows.items()
                      for index, (path, score) in enumerate(offers)))
    for _, iid, _, path in ordered[:fixed_count]:
        extras[iid].append(path)
    return {iid: [*head, *extras[iid]] for iid, (head, _) in windows.items()}


def pool_windows(base, cache):
    eligible = set(map(tuple, base['admitted_functions']))
    candidates = ((row['path'], row['qname']) for row in cache['pool'])
    return list(dict.fromkeys(key for key in candidates if key in eligible and not _is_test_path(key[0])))


def adaptive_pool(pools, difficulty):
    priority = sorted(pools, key=lambda iid: (-difficulty[iid], iid))
    wide = [iid for iid in priority[:len(priority) // 4] if len(pools[iid]) >= POOL_WINDOW + 4]
    narrow = [iid for iid in reversed(priority[-len(priority) // 4:]) if len(pools[iid]) >= POOL_WINDOW]
    shifted = min(len(wide), len(narrow))
    increase, decrease = set(wide[:shifted]), set(narrow[:shifted])
    return {iid: pool[:POOL_WINDOW + 4 * ((iid in increase) - (iid in decrease))] for iid, pool in pools.items()}


def calibration_features(base, plan):
    assessments = {entry['sid']: entry for entry in array(plan.get('assessments'))
                   if isinstance(entry, dict) and type(entry.get('sid')) is int}
    starts = {entry['sid'] for entry in array(plan.get('starts')) if isinstance(entry, dict) and type(entry.get('sid')) is int}
    file_rank = {path: rank for rank, path in enumerate(base['scoped_files'], 1)}
    for rank, loc in enumerate(base['locations'], 1):
        if loc['kind'] not in ('function', 'method'):
            continue
        sid = loc['sid']
        note = assessments.get(sid, {})
        score = note.get('score')
        score = min(1, max(0, score)) if type(score) in (float, int) else 0.0
        reciprocal = 1 / rank
        yield (loc['path'], loc['name']), [reciprocal, rank, score, float(sid in starts), float(sid in assessments),
                                          1 / file_rank.get(loc['path'], 20), float(loc['kind'] == 'method')]


def calibration_predictions(records, gold, repos):
    buckets = defaultdict(list)
    for iid, record in records.items():
        if gold[iid].m:
            exact = gold[iid].key_set()
            buckets[repos[iid]].extend((iid, features, tuple(key) in exact) for key, features in record['features'])
    predictions = defaultdict(list)
    for repo, test in sorted(buckets.items()):
        train = [entry for key, bucket in buckets.items() if key != repo for entry in bucket]
        if set(row[0] for row in train) & set(row[0] for row in test):
            raise ValueError('Calibration task leakage')
        train_labels = [label for _, _, label in train]
        rank_only = LogisticRegression().fit([features[:2] for _, features, _ in train], train_labels)
        with_evidence = LogisticRegression().fit([features for _, features, _ in train], train_labels)
        simple = rank_only.predict_proba([features[:2] for _, features, _ in test])[:, 1]
        expanded = with_evidence.predict_proba([features for _, features, _ in test])[:, 1]
        for (iid, _, label), p_rank, p_expanded in zip(test, simple, expanded):
            predictions[iid].append({'gold': label, 'rank_only': float(p_rank), 'with_evidence': float(p_expanded)})
    return predictions


def summarize(records, predictions, gold):
    file_stats, pool_stats, calibration = {}, {}, {}
    for strategy in ('fixed', 'adaptive'):
        file_sets = {iid: set(record['files'][strategy]) for iid, record in records.items()}
        pool_sets = {iid: set(map(tuple, record['pools'][strategy])) for iid, record in records.items()}
        file_stats[strategy] = {'slots': sum(map(len, file_sets.values())),
                               'complete': sum(set(gold[iid].gold_files) <= ranked for iid, ranked in file_sets.items())}
        pool_stats[strategy] = {'slots': sum(map(len, pool_sets.values())),
                               'targets': sum(len(gold[iid].key_set() & ranked) for iid, ranked in pool_sets.items()),
                               'complete': sum(bool(gold[iid].m) and gold[iid].key_set() <= ranked
                                               for iid, ranked in pool_sets.items())}
    if file_stats['fixed']['slots'] != file_stats['adaptive']['slots'] or pool_stats['fixed']['slots'] != pool_stats['adaptive']['slots']:
        raise ValueError('Fixed and dynamic budgets differ')
    examples = [row for candidates in predictions.values() for row in candidates]
    truth = [row['gold'] for row in examples]
    for key in ('rank_only', 'with_evidence'):
        probs = [row[key] for row in examples]
        groups = {}
        for low, high in [(0, 0.1), (0.1, 0.3), (0.3, 1)]:
            selected = [row for row in examples if low <= row[key] < high]
            groups[f'{low}-{high}'] = {'count': len(selected),
                                       'average_probability': statistics.mean(row[key] for row in selected) if selected else None,
                                       'precision': statistics.mean(row['gold'] for row in selected) if selected else None}
        calibration[key] = {'count': len(probs), 'brier': float(brier_score_loss(truth, probs)),
                            'log_loss': float(log_loss(truth, probs)), 'groups': groups}
    return {'tasks': len(records), 'model_calls': 0, 'files': file_stats, 'pools': pool_stats, 'calibration': calibration}


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    _, baseline, requests = paired.source_data()
    iids = lite_ids()
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cached = {row['iid']: row for row in map(json.loads, stream) if row['iid'] in issues}
    if set(iids) != baseline.keys() or any(cached[iid]['snapshot_id'] != snapshots[iid] for iid in iids):
        raise ValueError('Expected aligned Lite 300 artifacts')
    filename = PATHS.runs / '015-curaloc-innovations' / run_id
    filename.mkdir(parents=True, exist_ok=True)
    manifest = filename / 'manifest.json'
    frozen = {'source': paired.SOURCE, 'iids': iids, 'type': 'dynamic_budgets_and_calibration',
              'maximum_file_offers': 4, 'function_baseline': 20, 'function_transfer': 4}
    if manifest.exists() and frozen != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Continuation differs from the saved configuration')
    if not manifest.exists():
        save(manifest, frozen)
    windows = {iid: window_offers(baseline[iid], cached[iid], issues[iid]['problem_statement']) for iid in iids}
    pools = {iid: pool_windows(baseline[iid], cached[iid]) for iid in iids}
    difficulty = {iid: len(set(tokenize_text(issues[iid]['problem_statement']))) for iid in iids}
    allocated_files = adaptive_windows(windows)
    allocated_pool = adaptive_pool(pools, difficulty)
    records = {row['iid']: row for row in rows(filename / 'rows.jsonl')}
    for iid in iids:
        if iid in records:
            continue
        head, offers = windows[iid]
        plan = json_object(requests[iid, 'plan']['text'])
        row = {'iid': iid, 'files': {'fixed': [*head, *[p for p, _ in offers[:2]]], 'adaptive': allocated_files[iid]},
               'pools': {'fixed': pools[iid][:POOL_WINDOW], 'adaptive': allocated_pool[iid]},
               'features': list(calibration_features(baseline[iid], plan))}
        append(filename / 'rows.jsonl', row)
        records[iid] = row
        memguard.check(RSS_LIMIT, iid)
        if len(records) % 50 == 0:
            print(f'{len(records)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    if set(records) != set(iids):
        raise ValueError('Saved rows contain unexpected instances')
    gold = load_gold(iids)
    preds = calibration_predictions(records, gold, {iid: issues[iid]['repo'] for iid in iids})
    save(filename / 'out_of_repository_predictions.json', preds)
    save(filename / 'summary.json', summarize(records, preds, gold))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
