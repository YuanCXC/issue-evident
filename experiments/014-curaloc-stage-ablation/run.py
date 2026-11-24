"""Paired CuraLoc file, admission, and source ablation using existing plans."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import gc
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'experiments/012-curaloc/code'))

from run import (BatchBlocked, KS, MODEL, PATHS, RSS_LIMIT, RetryIssue, ServiceBlocked,
                 Transport, aggregate_ranked, append, evaluate_ranked, issue_batch, load_env,
                 load_gold, memguard, openai, rows, save)
from curaloc import Repository, evidence_order, final_prompt, json_object, rank_results, ranked_files
from pool import _is_test_path
import psutil


paired_spec = spec_from_file_location('curaloc_evidence_pair', ROOT / 'experiments/013-curaloc-evidence/run.py')
paired = module_from_spec(paired_spec)
paired_spec.loader.exec_module(paired)

ARMS = ('A_original', 'B_evidence', 'C_files', 'D_admission', 'E_combined')
PAIR_RUN = ROOT / 'runs/curaloc-base/013-curaloc-evidence/20261116T100133-siliconflow-paired24'
OUT = ROOT / 'runs/curaloc-base/014-curaloc-stage-ablation'


def variants(repo, issue, cache, baseline, requests, fits):
    iid = baseline['iid']
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    paths = paths[:10]
    admitted = repo.admit(paths)
    plan = json_object(requests[iid, 'plan']['text'])
    evidence, starts, assessments = evidence_order(repo, plan, admitted)
    render = lambda sids: final_prompt(issue, repo, plan, sids, starts, assessments, fits)
    original_prompt, shown = render(evidence)
    if (paired.fingerprint(original_prompt) != requests[iid, 'rank']['prompt_sha256']
            or [list(key) for key in paired.function_keys(repo, shown)] != baseline['visible_functions']):
        raise ValueError(f'Historical S3 mismatched for {iid}')

    added_files = [p for p in dict.fromkeys(cache['s0_paths'])
                   if p in repo.source and p not in paths and not _is_test_path(p)][:2]
    shown_set, admitted_set = set(shown), set(admitted)
    evidence_extra = [sid for sid in paired.bm25_sids(repo, admitted, cache) if sid not in shown_set][:2]
    bm25_paths = [*paths[3:], *added_files]
    eligible = [sid for path in bm25_paths for sid in repo.by_file[path] if sid not in admitted_set]
    ranked = paired.bm25_sids(repo, eligible, cache)
    ranked_by_file = defaultdict(list)
    for sid in ranked:
        ranked_by_file[repo.symbols[sid].path].append(sid)
    file_extra = [sid for path in added_files for sid in ranked_by_file[path][:2]]
    admission_extra = [sid for sid in ranked if repo.symbols[sid].path in paths[3:]][:2]
    # Interleave the three sources so each can contribute before an input cutoff.
    combined = [sids[i] for i in range(4) for sids in (evidence_extra, file_extra, admission_extra) if i < len(sids)]
    selections = ([], evidence_extra, file_extra, admission_extra, combined)
    results = {arm: render([*shown, *sids]) if sids else (original_prompt, shown)
               for arm, sids in zip(ARMS, selections)}
    return results, added_files


def wait_for_pair(pid, out):
    if pid is None:
        return
    try:
        process = psutil.Process(pid)
        if any('013-curaloc-evidence/run.py' in arg.replace('\\', '/') for arg in process.cmdline()):
            save(out / 'waiting.json', {'predecessor_pid': pid, 'predecessor': PAIR_RUN.name})
            print(f'Waiting for evidence worker PID {pid}', flush=True)
            process.wait()
    except psutil.NoSuchProcess:
        pass
    check_ledger(PAIR_RUN)


def check_ledger(path):
    confirmed = {(r['iid'], r['attempt']) for r in rows(path / 'requests.jsonl')}
    if any((r['iid'], r['attempt']) not in confirmed for r in rows(path / 'started.jsonl')):
        raise ServiceBlocked(f'Unconfirmed request in {path.name}')


def read_existing_pair():
    return {(r['iid'], r['prompt_sha256']): r for r in rows(PAIR_RUN / 'arms.jsonl') if r['arm'] == 'B_bm25_plus2'}


def run_case(repo, issue, cached, base, requests, transport, out, saved, earlier):
    iid = base['iid']
    prompts, added_files = variants(repo, issue, cached, base, requests, lambda p: transport.fits('rank', p))
    shared = {}
    for arm, (prompt, shown) in prompts.items():
        digest = paired.fingerprint(prompt)
        if arm in saved:
            if saved[arm]['prompt_sha256'] != digest:
                raise ValueError(f'Saved arm mismatched for {iid}/{arm}')
            shared.setdefault(digest, saved[arm])
            continue
        known = shared.get(digest) or earlier.get((iid, digest))
        if arm == ARMS[0]:
            source = requests[iid, 'rank']
            functions, files = base['functions'], base['files']
            usage = {key: source[key] for key in ('prompt_tokens', 'completion_tokens')}
            reply_from = 'historical_baseline'
        elif known:
            functions, files, usage = known['functions'], known['files'], known['usage']
            reply_from = known['arm']
        else:
            request_id = f'{iid}/{arm}'
            order = transport.request(request_id, 'rank', prompt, lambda reply: rank_results(reply, shown))
            source = next(e for e in reversed(transport.finished) if e['iid'] == request_id and e['status'] == 'ok')
            functions = paired.function_keys(repo, order)
            files = list(dict.fromkeys(repo.symbols[sid].path for sid in order))
            usage = {key: source[key] for key in ('prompt_tokens', 'completion_tokens')}
            reply_from = 'new'
        row = {'iid': iid, 'arm': arm, 'prompt_sha256': digest, 'functions': functions, 'files': files,
               'visible_functions': paired.function_keys(repo, shown), 'visible_sids': shown,
               'window_extra': added_files if arm in ('C_files', 'E_combined') else [],
               'usage': usage, 'reply_from': reply_from}
        append(out / 'arms.jsonl', row)
        shared.setdefault(digest, row)
        saved[arm] = row


def bootstrap_interval(deltas):
    rng = random.Random(20261116)
    estimates = sorted(statistics.mean(rng.choices(deltas, k=len(deltas))) for _ in range(5000))
    return [estimates[125], estimates[4874]]


def summarize(out, completed, events):
    gold = load_gold(completed)
    function_iids = [iid for iid in completed if gold[iid].targets]
    evaluated, totals, comparisons = {}, {}, {}
    for arm in ARMS:
        arm_rows = {iid: task['arms'][arm] for iid, task in completed.items()}
        evaluated[arm] = {iid: evaluate_ranked(arm_rows[iid]['functions'], gold[iid].targets, ks=KS, iid=iid)
                          for iid in completed}
        totals[arm] = {
            'functions': aggregate_ranked(list(evaluated[arm].values()), ks=KS),
            'file_mrr': statistics.mean(next((1 / j for j, p in enumerate(r['files'], 1)
                                             if p in gold[iid].gold_files), 0) for iid, r in arm_rows.items()),
            'complete_source_coverage': sum(set(gold[iid].targets) <= set(map(tuple, arm_rows[iid]['visible_functions']))
                                            for iid in function_iids),
            'median_rank_prompt_tokens': statistics.median(
                [r['usage']['prompt_tokens'] for r in arm_rows.values() if r['usage']['prompt_tokens'] is not None] or [0]),
            'new_successful_requests': sum(r['reply_from'] == 'new' for r in arm_rows.values()),
        }
    for arm in ARMS[1:]:
        deltas = [(evaluated[arm][iid].per_k[10]['hits'] - evaluated[ARMS[0]][iid].per_k[10]['hits'])
                  / len(gold[iid].targets) for iid in function_iids]
        comparisons[arm] = {'recall_delta': statistics.mean(deltas), 'recall_ci95': bootstrap_interval(deltas),
                            'gained': sum(d > 0 for d in deltas), 'lost': sum(d < 0 for d in deltas),
                            'tied': sum(d == 0 for d in deltas)}
    save(out / 'summary.json', {'tasks': len(completed), 'function_tasks': len(function_iids),
                               'arms': totals, 'paired_vs_historical': comparisons,
                               'http_attempts': len(events), 'request_statuses': dict(Counter(e['status'] for e in events))})


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, requests = paired.source_data()
    out = OUT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    if not manifest.exists():
        iids = paired.choose_tasks(baseline, requests, args.count)
        save(manifest, {'source': paired.SOURCE, 'iids': iids, 'arms': list(ARMS), 'model': MODEL,
                        'context': original['context_estimate'], 'selection_count': len(baseline),
                        'practical_macro_recall_delta': 0.05, 'model_tools': 0, 'embeddings': 0})
    spec = json.loads(manifest.read_text(encoding='utf-8'))
    if (spec['source'] != paired.SOURCE or spec['arms'] != list(ARMS)
            or spec['context'] != original['context_estimate'] or spec['model'] != MODEL):
        raise ValueError('Frozen experiment manifest differs')
    issues, snapshots = issue_batch(spec['iids'])
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cache = {r['iid']: r for r in map(json.loads, stream) if r['iid'] in issues}
    if any(cache[iid]['snapshot_id'] != snapshot for iid, snapshot in snapshots.items()):
        raise ValueError('Mismatched BM25 snapshot')
    if args.preflight:
        estimator = Transport(out, spec['context'], 0, None, full=True)
        with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
            for iid in spec['iids'][:args.preflight]:
                issue = issues[iid]
                repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
                try:
                    prompts, added = variants(repo, issue['problem_statement'], cache[iid], baseline[iid], requests,
                                              lambda text: estimator.fits('rank', text))
                    print(iid, added, {arm: len(shown) for arm, (_, shown) in prompts.items()}, flush=True)
                finally:
                    del repo
                    gc.collect()
                memguard.check(RSS_LIMIT, iid)
        return

    wait_for_pair(args.wait_pid, out)
    check_ledger(paired.RUNS / paired.SOURCE)
    earlier = read_existing_pair()
    env = load_env()
    endpoint = urlsplit(env['LLM_BASE_URL'])
    if (endpoint.scheme, endpoint.hostname, env.get('LLM_MODEL')) != ('https', 'api.siliconflow.cn', MODEL):
        raise ValueError('Expected SiliconFlow China and Qwen3-8B')
    saved = defaultdict(dict)
    for row in rows(out / 'arms.jsonl'):
        saved[row['iid']][row['arm']] = row
    completed = {r['iid']: r for r in rows(out / 'rows.jsonl')}
    with openai.OpenAI(base_url=env['LLM_BASE_URL'], api_key=env['LLM_API_KEY'], max_retries=0,
                       timeout=openai.Timeout(300, connect=15)) as client, closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        transport = Transport(out, spec['context'], 0, client, full=True)
        pending = [iid for iid in spec['iids'] if iid not in completed]
        while pending:
            retry = []
            for iid in pending:
                issue = issues[iid]
                print(f'{iid} {len(completed)}/{len(issues)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
                repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
                try:
                    run_case(repo, issue['problem_statement'], cache[iid], baseline[iid], requests,
                             transport, out, saved[iid], earlier)
                except RetryIssue as exc:
                    append(out / 'pending.jsonl', {'iid': iid, 'error': str(exc)})
                    retry.append(iid)
                except (BatchBlocked, ServiceBlocked) as exc:
                    append(out / 'pending.jsonl', {'iid': iid, 'error': str(exc)})
                    raise
                else:
                    result = {'iid': iid, 'arms': saved[iid]}
                    append(out / 'rows.jsonl', result)
                    completed[iid] = result
                finally:
                    del repo
                    gc.collect()
                memguard.check(RSS_LIMIT, iid)
            if retry and len(retry) == len(pending) and transport.next_request <= time.monotonic():
                time.sleep(10)
            pending = retry
    if set(completed) != set(spec['iids']):
        raise ValueError('Completed cases differ from frozen cohort')
    summarize(out, completed, transport.finished)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--count', type=int, default=48)
    parser.add_argument('--preflight', type=int, default=0)
    parser.add_argument('--wait-pid', type=int)
    options = parser.parse_args()
    if (Path(options.run_id).name != options.run_id or options.run_id in ('.', '..')
            or options.count < 1 or options.preflight < 0):
        parser.error('Expected a directory name and positive task count')
    run(options)
