"""Re-rank a fixed cohort using real Qwen3-8B calls and exact-prompt reuse."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import gc
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'experiments/012-curaloc/code'))

from run import (KS, MODEL, PATHS, RSS_LIMIT, RUNS, RetryIssue, ServiceBlocked, Transport,
                 aggregate_ranked, append, evaluate_ranked, issue_batch, load_env, load_gold,
                 memguard, openai, rows, save)
from curaloc import Repository, rank_results


spec = spec_from_file_location('curaloc_innovation_replay', Path(__file__).with_name('run.py'))
replay = module_from_spec(spec)
spec.loader.exec_module(replay)
paired = replay.paired
EARLIER = [PATHS.runs / '013-curaloc-evidence/20261116T100133-siliconflow-paired24',
           PATHS.runs / '014-curaloc-stage-ablation/20261116-siliconflow-paired48']
COMPARISONS = {
    'covered': 'bm25', 'feedback': 'covered', 'binding_admit': 'static_admit',
    'focused_skeleton': 'bm25', 'static_skeleton': 'bm25', 'covered_binding': 'covered_static',
    'skeleton': 'bm25', 'plan_expansion': 'bm25',
}


def confirm_ledger(path):
    identity = lambda row: (row['iid'], row['attempt'])
    confirmed = {identity(row) for row in rows(path / 'requests.jsonl')}
    if any(identity(row) not in confirmed for row in rows(path / 'started.jsonl')):
        raise ServiceBlocked(f'Unconfirmed request in {path.name}')


def existing_ranks(baseline, requests, iids, earlier):
    known = {}
    for iid in iids:
        event = requests[iid, 'rank']
        known[iid, event['prompt_sha256']] = {
            'functions': baseline[iid]['functions'], 'files': baseline[iid]['files'],
            'usage': {key: event[key] for key in ('prompt_tokens', 'completion_tokens')},
            'reply_from': paired.SOURCE,
        }
    for path in earlier:
        for row in rows(path / 'arms.jsonl'):
            if row['iid'] in iids:
                known.setdefault((row['iid'], row['prompt_sha256']), {**row, 'reply_from': path.name})
    return known


def score(complete, arms, out, events):
    gold = load_gold(complete)
    by_arm, metrics, comparisons = {}, {}, {}
    for arm in arms:
        selected = [complete[iid][arm] for iid in complete]
        by_arm[arm] = {r['iid']: evaluate_ranked(r['functions'], gold[r['iid']].targets, ks=KS, iid=r['iid'])
                       for r in selected}
        metrics[arm] = {
            'functions': aggregate_ranked(list(by_arm[arm].values()), ks=KS),
            'file_mrr': statistics.mean(next((1 / rank for rank, path in enumerate(row['files'], 1)
                                             if path in gold[row['iid']].gold_files), 0) for row in selected),
            'median_prompt_tokens': statistics.median(row['usage']['prompt_tokens'] for row in selected
                                                       if row['usage']['prompt_tokens'] is not None),
            'new_ranks': sum(row['reply_from'] == 'new' for row in selected),
        }
    for arm in arms:
        control = COMPARISONS.get(arm, 'original')
        if arm == control or control not in by_arm:
            continue
        deltas = [(by_arm[arm][iid].per_k[10]['hits'] - by_arm[control][iid].per_k[10]['hits']) / gold[iid].m
                  for iid in complete if gold[iid].m]
        comparisons[arm] = {'control': control, 'macro_recall_at_10_delta': statistics.mean(deltas),
                            **{name: sum(condition(d) for d in deltas) for name, condition in (
                                ('wins', lambda delta: delta > 0), ('losses', lambda delta: delta < 0),
                                ('ties', lambda delta: delta == 0))}}
    save(out / 'summary.json', {'tasks': len(complete), 'model': MODEL, 'model_tools': 0, 'arms': metrics,
                               'comparisons': comparisons, 'http_attempts': len(events),
                               'request_statuses': dict(Counter(event['status'] for event in events))})


def rank_case(iid, repo, prompts, arms, estimates, known, partial, transport, out):
    for arm in arms:
        prompt, shown = prompts[arm]
        digest = paired.fingerprint(prompt)
        if estimates and estimates['arms'][arm]['prompt_sha256'] != digest:
            raise ValueError(f'Offline prompt differs for {iid}/{arm}')
        if arm in partial:
            if partial[arm]['prompt_sha256'] != digest:
                raise ValueError(f'Rank checkpoint differs for {iid}/{arm}')
            continue
        source = known.get((iid, digest))
        if source is None:
            request_id = f'{iid}/{arm}'
            order = transport.request(request_id, 'rank', prompt, lambda reply: rank_results(reply, shown))
            event = next(e for e in reversed(transport.finished) if e['iid'] == request_id and e['status'] == 'ok')
            source = {'functions': paired.function_keys(repo, order),
                      'files': list(dict.fromkeys(repo.symbols[sid].path for sid in order)),
                      'usage': {key: event[key] for key in ('prompt_tokens', 'completion_tokens')},
                      'reply_from': 'new'}
        record = {key: source[key] for key in ('functions', 'files', 'usage', 'reply_from')}
        record.update(iid=iid, arm=arm, prompt_sha256=digest)
        append(out / 'arms.jsonl', record)
        partial[arm] = record
        known.setdefault((iid, digest), {**record, 'reply_from': f'same_prompt:{arm}'})


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, requests = paired.source_data()
    with (EARLIER[-1] / 'manifest.json').open(encoding='utf-8') as stream:
        iids = json.load(stream)['iids'][:args.count]
    if len(iids) != args.count:
        raise ValueError('Expected a prefix of the fixed 48-task paired cohort')
    arms = list(dict.fromkeys(('original', *[COMPARISONS.get(arm, 'original') for arm in args.arms], *args.arms)))
    out = PATHS.runs / replay.EXPERIMENT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    context = original['context_estimate']
    frozen = {'iids': iids, 'arms': arms, 'context': context, 'model': MODEL, 'source': paired.SOURCE,
              'offline_run': args.offline, 'model_tools': 0}
    earlier = EARLIER
    build_prompts = replay.variants
    if args.packing_expansion:
        from packing import plan_variants

        frozen['source_variant'] = 'packing_expansion'
        earlier = [*earlier, out.with_name('20261116-live-paired24')]
        build_prompts = plan_variants
    if manifest.exists():
        if frozen != json.loads(manifest.read_text(encoding='utf-8')):
            raise ValueError('Live manifest differs from the proposed cohort or arms')
    else:
        save(manifest, frozen)
    offline = {row['iid']: row for row in rows(out.with_name(args.offline) / 'rows.jsonl') if row['iid'] in iids}
    if set(offline) != set(iids):
        raise ValueError('All live cases must first complete the offline replay')
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cached = {row['iid']: row for row in map(json.loads, stream) if row['iid'] in issues}
    if any(cached[iid]['snapshot_id'] != snapshots[iid] for iid in iids):
        raise ValueError('Mismatched BM25 cache')
    for path in (RUNS / paired.SOURCE, *earlier, out):
        confirm_ledger(path)
    known = existing_ranks(baseline, requests, iids, earlier)
    partial = defaultdict(dict)
    for row in rows(out / 'arms.jsonl'):
        partial[row['iid']][row['arm']] = row
        known.setdefault((row['iid'], row['prompt_sha256']), {**row, 'reply_from': f'same_prompt:{row["arm"]}'})
    pending = [iid for iid in iids if set(partial[iid]) != set(arms)]
    if args.preflight:
        new = [(iid, digest) for iid in pending for digest in dict.fromkeys(
            offline[iid]['arms'][arm]['prompt_sha256'] for arm in arms if arm not in partial[iid]) if (iid, digest) not in known]
        print(f'{len(iids)} paired tasks, {len(arms)} arms, {len(new)} new requests before retries', flush=True)
        return
    env = load_env()
    endpoint = urlsplit(env['LLM_BASE_URL'])
    if (endpoint.scheme, endpoint.hostname, env.get('LLM_MODEL')) != ('https', 'api.siliconflow.cn', MODEL):
        raise ValueError('Expected SiliconFlow China and Qwen3-8B')
    complete = {row['iid']: row['arms'] for row in rows(out / 'rows.jsonl')}
    for iid in iids:
        if iid not in pending and iid not in complete:
            complete[iid] = partial[iid]
            append(out / 'rows.jsonl', {'iid': iid, 'arms': complete[iid]})
    with openai.OpenAI(base_url=env['LLM_BASE_URL'], api_key=env['LLM_API_KEY'], max_retries=0,
                       timeout=openai.Timeout(300, connect=15)) as client, closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        transport = Transport(out, context, 0, client, full=True)
        while pending:
            retry = []
            for iid in pending:
                issue = issues[iid]
                repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
                try:
                    prompts = build_prompts(repo, issue['problem_statement'], cached[iid], baseline[iid], requests, transport)[0]
                    rank_case(iid, repo, prompts, arms, offline[iid], known, partial[iid], transport, out)
                except RetryIssue as exc:
                    append(out / 'pending.jsonl', {'iid': iid, 'error': str(exc)})
                    retry.append(iid)
                else:
                    complete[iid] = partial[iid]
                    append(out / 'rows.jsonl', {'iid': iid, 'arms': complete[iid]})
                    if len(complete) % 8 == 0 or len(complete) == len(iids):
                        print(f'{len(complete)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
                finally:
                    del repo
                    gc.collect()
                memguard.check(RSS_LIMIT, iid)
            if retry and len(retry) == len(pending) and transport.next_request <= time.monotonic():
                time.sleep(10)
            pending = retry
    if set(complete) != set(iids):
        raise ValueError('Expected a valid response for every case')
    score(complete, arms, out, transport.finished)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--offline', default='20261116-offline-lite300')
    parser.add_argument('--count', type=int, default=24)
    parser.add_argument('--arms', required=True, nargs='+', choices=(*replay.ARMS, 'skeleton', 'plan_expansion'))
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--packing-expansion', action='store_true')
    args = parser.parse_args()
    if any(Path(name).name != name or name in ('.', '..') for name in (args.run_id, args.offline)):
        parser.error('Expected directory names for runs')
    if not 1 <= args.count <= 48:
        parser.error('Expected a task count between 1 and 48')
    valid_arms = {'original', 'bm25', 'skeleton', 'plan_expansion'} if args.packing_expansion else set(replay.ARMS)
    if not set(args.arms) <= valid_arms:
        parser.error('Expected arms available in the selected source experiment')
    run(args)
