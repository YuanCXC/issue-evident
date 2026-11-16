"""Replay matched CuraLoc source, planning, and ranking variants on frozen data."""
from __future__ import annotations

import argparse
from contextlib import closing
import gc
import gzip
import json
from pathlib import Path
import sqlite3
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'experiments/015-curaloc-innovations'))

from rank import (EARLIER, KS, PATHS, RSS_LIMIT, Repository, Transport, aggregate_ranked, append,
                  evaluate_ranked, issue_batch, load_gold, memguard, paired, rows, save)
from ablation import PAIRS, compare_case


EXPERIMENT = '016-curaloc-relational-ablation'
LIVE_ARMS = ('original', 'bm25', 'flat_relations', '20_stitch')


def case_metrics(iid, repo, case, gold, estimator):
    files, admission, candidates, prompts, ranking, diagnostics = case
    result = {'iid': iid, 'target_count': gold.m, 'file_count': len(set(gold.gold_files)), 'diagnostics': diagnostics}
    result['file'] = {arm: {'files': paths, 'hits': len(set(paths) & set(gold.gold_files))} for arm, paths in files.items()}
    for stage, values in [('admission', admission), ('candidate', candidates),
                          ('source', {arm: shown for arm, (_, shown) in prompts.items()})]:
        result[stage] = {}
        for arm, sids in values.items():
            predicted = paired.function_keys(repo, sids)
            data = {'hits': len(gold.key_set() & set(predicted)), 'size': len(sids), 'sids': sids}
            if stage == 'source':
                text = prompts[arm][0]
                data.update(prompt_sha256=paired.fingerprint(text), input_estimate=estimator.estimate(text))
            result[stage][arm] = data
    result['rank'] = {arm: {'symbols': sids, 'functions': paired.function_keys(repo, sids),
                           'files': list(dict.fromkeys(repo.symbols[sid].path for sid in sids))}
                      for arm, sids in ranking.items()}
    ids = {sid for arm in LIVE_ARMS for sid in prompts[arm][1]}
    result['live_inputs'] = {
        'symbols': {sid: [repo.symbols[sid].path, repo.symbols[sid].name, repo.symbols[sid].kind] for sid in sorted(ids)},
        'prompts': {result['source'][arm]['prompt_sha256']: prompts[arm][0] for arm in LIVE_ARMS},
    }
    return result


def summarize(records, gold):
    rollups, comparisons = {}, {}
    function_rows = [record for record in records if record['target_count']]
    for stage, endpoint, eligible in [('file', 'file_count', records), ('admission', 'target_count', function_rows),
                                      ('candidate', 'target_count', function_rows), ('source', 'target_count', function_rows)]:
        rollups[stage] = {}
        for arm in records[0][stage]:
            values = [record[stage][arm] for record in eligible]
            total_key = 'files' if stage == 'file' else 'sids'
            summary = {'hits': sum(row['hits'] for row in values),
                       'complete': sum(row['hits'] == record[endpoint] for row, record in zip(values, eligible)),
                       'median_slots': statistics.median(len(row[total_key]) for row in values)}
            if stage == 'source':
                summary['median_input_estimate'] = statistics.median(row['input_estimate'] for row in values)
            rollups[stage][arm] = summary
    ranking = {arm: {row['iid']: evaluate_ranked(row['rank'][arm]['functions'], gold[row['iid']].targets,
                                                ks=KS, iid=row['iid']) for row in records} for arm in records[0]['rank']}
    rollups['rank'] = {arm: aggregate_ranked(list(evals.values()), ks=KS) for arm, evals in ranking.items()}
    for arm, (stage, control) in PAIRS.items():
        eligible = records if stage == 'file' else function_rows
        if stage == 'rank':
            delta = [ranking[arm][row['iid']].per_k[10]['ndcg'] - ranking[control][row['iid']].per_k[10]['ndcg']
                     for row in eligible]
            changed = sum(row['rank'][arm]['symbols'] != row['rank'][control]['symbols'] for row in records)
        else:
            delta = [row[stage][arm]['hits'] - row[stage][control]['hits'] for row in eligible]
            key = {'file': 'files', 'source': 'prompt_sha256'}.get(stage, 'sids')
            changed = sum(row[stage][arm][key] != row[stage][control][key] for row in records)
        comparisons[arm] = {'control': control, 'stage': stage, 'changed': changed,
                            'wins': sum(d > 0 for d in delta), 'losses': sum(d < 0 for d in delta),
                            'ties': sum(d == 0 for d in delta), 'delta_sum': sum(delta), 'delta_mean': statistics.mean(delta)}
    diagnostics = {name: sum(bool(rec['diagnostics'][name]) for rec in records) for name in records[0]['diagnostics']}
    diagnostics['formal_parameter_conflict_tasks'] = sum(any(reason.startswith('absent_parameter:')
                                                              for reasons in row['diagnostics']['conflicts'].values() for reason in reasons)
                                                         for row in records)
    return {'tasks': len(records), 'function_tasks': len(function_rows), 'targets': sum(row['target_count'] for row in records),
            'model_calls': 0, 'diagnostics': diagnostics, 'arms': rollups, 'comparisons': comparisons}


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, replies = paired.source_data()
    frozen_cohort = json.loads((EARLIER[-1] / 'manifest.json').read_text(encoding='utf-8'))['iids']
    assigned = frozen_cohort[args.offset:args.offset + args.count]
    if len(assigned) != args.count:
        raise ValueError('Requested validation cohort exceeds the fixed 48 tasks')
    issues, snapshots = issue_batch(assigned)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cached = {r['iid']: r for r in map(json.loads, stream) if r['iid'] in issues}
    if any(cached[iid]['snapshot_id'] != snapshots[iid] for iid in assigned):
        raise ValueError('BM25 cache and frozen snapshots differ')
    out = PATHS.runs / EXPERIMENT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    frozen = {'iids': assigned, 'source': paired.SOURCE, 'context': original['context_estimate'],
              'selector_pairs': {k: list(v) for k, v in PAIRS.items()}, 'new_model_calls': 0}
    if args.alternate_feedback:
        frozen['alternate_feedback'] = True
    if manifest.exists() and frozen != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Frozen cohort differs')
    if not manifest.exists():
        save(manifest, frozen)
    gold = load_gold(assigned)
    estimator = Transport(out, frozen['context'], 0, None, full=True)
    saved = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for iid in assigned:
            if iid in saved:
                continue
            issue = issues[iid]
            repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
            try:
                trial = compare_case(repo, issue['problem_statement'], cached[iid], baseline[iid], replies, estimator, paired,
                                     alternate_feedback=args.alternate_feedback)
                row = case_metrics(iid, repo, trial, gold[iid], estimator)
                append(out / 'rows.jsonl', row)
                saved[iid] = row
            finally:
                del repo
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if len(saved) % 8 == 0 or len(saved) == len(assigned):
                print(f'{len(saved)}/{len(assigned)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    if set(saved) != set(assigned):
        raise ValueError('Replay contains an unexpected task')
    save(out / 'summary.json', summarize([saved[iid] for iid in assigned], gold))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--count', type=int, default=24)
    parser.add_argument('--alternate-feedback', action='store_true')
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..') or args.count < 1 or args.offset < 0:
        parser.error('Expected a directory name, positive count and nonnegative offset')
    run(args)
