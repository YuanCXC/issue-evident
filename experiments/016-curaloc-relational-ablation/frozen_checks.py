"""Check complementary variants when narrowly defined relation rules rarely fire."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import re

from replay import (EXPERIMENT, KS, PATHS, RSS_LIMIT, aggregate_ranked, append, evaluate_ranked,
                    issue_batch, load_gold, memguard, paired, rows, save)
from ablation import OWNERS
from curaloc import PERSPECTIVES, array, json_object, probability
from mechanisms import terms
from pool import _is_test_path


NOTE = re.compile(r'^SID (\d+) .*? \((?:assessed|adjacent)\) (\{.*\})$', re.M)


def supplemental(base, cached, votes):
    shown = set(map(tuple, base['visible_functions']))
    allowed = set(map(tuple, base['admitted_functions'])) - shown
    candidates = list(dict.fromkeys((entry['path'], entry['qname']) for entry in cached['pool']
                                    if (entry['path'], entry['qname']) in allowed and not _is_test_path(entry['path'])))[:32]
    support = Counter(path for perspective in PERSPECTIVES for path in {vote.get('path')
                      for vote in array(votes.get(perspective)) if isinstance(vote, dict) and isinstance(vote.get('path'), str)})
    lexical = {key: 1 / (1 + index / 6) for index, key in enumerate(candidates)}
    # Additional weight when strong function retrieval and file-perspective support disagree.
    def priority(key):
        return lexical[key] + 0.35 * max(0.0, lexical[key] - support[key[0]] / len(PERSPECTIVES))

    return {'bm25': candidates[:2], 'disagreement': sorted(candidates, key=lambda key: -priority(key))[:2]}


def graph_notes(record, issue):
    if not record:
        return {}
    digest = record['source']['flat_relations']['prompt_sha256']
    prompt = record['live_inputs']['prompts'][digest]
    query = terms(issue)
    result = {}
    for sid, raw in NOTE.findall(prompt):
        note = json.loads(raw)
        names = [term for _, _, kind, values in note.get('source_relations', []) if kind != 'call' for term in values]
        if names:
            result[int(sid)] = len(query & set().union(*(terms(name) for name in names)))
    return result


def final_orders(base, plan, evidence):
    original = base['locations']
    start_order = {loc['sid']: rank for rank, loc in enumerate(original, 1)}
    notes = {item['sid']: item for item in array(plan.get('assessments'))
             if isinstance(item, dict) and type(item.get('sid')) is int}
    roles = {sid: notes.get(sid, {}).get('role') for sid in start_order}
    scores = {sid: probability(notes.get(sid, {}).get('score')) or 0 for sid in start_order}
    solo = {sid: 1 / (rank + 2) + 0.035 * (roles[sid] in OWNERS) for sid, rank in start_order.items()}
    combined = dict(solo)
    for entry in original:
        if entry['kind'] != 'method' or entry['owner'] is None:
            continue
        sid = entry['sid']
        partners = [other['sid'] for other in original if other['kind'] == 'method' and other['owner'] == entry['owner']
                    and other['sid'] != sid and roles[other['sid']] is not None and roles[sid] is not None
                    and roles[other['sid']] != roles[sid]
                    and (roles[sid] in OWNERS or roles[other['sid']] in OWNERS)]
        if partners:
            combined[sid] += max(0.1 * scores[other] / start_order[other] ** 0.5 for other in partners)
    support = {sid: min(0.10, 0.04 * evidence.get(sid, 0)) for sid in start_order}
    separate = {sid: solo[sid] + support[sid] for sid in start_order}
    agreement = {sid: solo[sid] + support[sid] * (1.0 if roles[sid] in OWNERS else 0.5) for sid in start_order}
    trial = {'ranks': {}}
    for name, priorities in [('independent', solo), ('paired_owner', combined),
                             ('source_support', separate), ('corroborated_support', agreement)]:
        order = sorted(original, key=lambda loc: (-priorities[loc['sid']], start_order[loc['sid']]))
        trial['ranks'][name] = {'sids': [loc['sid'] for loc in order],
                                'functions': [(loc['path'], loc['name']) for loc in order if loc['kind'] in ('method', 'function')]}
    return trial['ranks']


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    _, baseline, requests = paired.source_data()
    issues, snapshots = issue_batch(list(baseline))
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cache = {item['iid']: item for item in map(json.loads, stream) if item['iid'] in issues}
    if set(baseline) != snapshots.keys() or any(cache[iid]['snapshot_id'] != snapshots[iid] for iid in baseline):
        raise ValueError('Frozen cohorts or snapshots differ')
    root = PATHS.runs / EXPERIMENT
    evidence_rows = {row['iid']: row for row in rows(root / '20261116-offline-paired48/rows.jsonl')}
    if len(evidence_rows) != 48:
        raise ValueError('Complete 48-task relationship replay required')
    out = root / run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    ref = {'iids': list(baseline), 'evidence_iids': list(evidence_rows), 'model_calls': 0}
    if manifest.exists() and json.loads(manifest.read_text(encoding='utf-8')) != ref:
        raise ValueError('Frozen follow-up manifest differs')
    if not manifest.exists():
        save(manifest, ref)
    complete = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    for iid, base in baseline.items():
        if iid in complete:
            continue
        tags = json_object(requests[iid, 'files']['text'])
        plan = json_object(requests[iid, 'plan']['text'])
        evidence = graph_notes(evidence_rows.get(iid), issues[iid]['problem_statement'])
        record = {'iid': iid, 'checks': supplemental(base, cache[iid], tags), 'ranks': final_orders(base, plan, evidence)}
        append(out / 'rows.jsonl', record)
        complete[iid] = record
        memguard.check(RSS_LIMIT, iid)
        if len(complete) % 50 == 0:
            print(f'{len(complete)}/300 rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    if len(complete) != 300 or set(complete) != baseline.keys():
        raise ValueError('Incomplete frozen follow-up')
    gold = load_gold(complete)
    checks = {}
    for arm in ('bm25', 'disagreement'):
        checks[arm] = {'hits': sum(len(gold[iid].key_set() & set(map(tuple, row['checks'][arm]))) for iid, row in complete.items()),
                       'changed': sum(row['checks'][arm] != row['checks']['bm25'] for row in complete.values())}
    ranks = {}
    for arm, control, iids in [('independent', 'independent', complete), ('paired_owner', 'independent', complete),
                               ('source_support', 'source_support', evidence_rows), ('corroborated_support', 'source_support', evidence_rows)]:
        selected = [complete[iid]['ranks'] for iid in iids]
        tagged = [evaluate_ranked(row[arm]['functions'], gold[iid].targets, ks=KS, iid=iid)
                  for row, iid in zip(selected, iids)]
        ranks[arm] = {'changed': sum(row[arm]['sids'] != row[control]['sids'] for row in selected),
                      'metrics': aggregate_ranked(tagged, ks=KS)}
    save(out / 'summary.json', {'tasks': len(complete), 'evidence_tasks': len(evidence_rows), 'new_model_calls': 0,
                               'check_opportunity_before_context_cutoff': checks, 'fixed_rank': ranks})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
