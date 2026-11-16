"""Verify grouped evidence with real SiliconFlow Qwen3-8B ranking."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import time
from urllib.parse import urlsplit

from replay import EXPERIMENT, LIVE_ARMS, PATHS, RSS_LIMIT, append, memguard, paired, rows, save
import rank
from curaloc import rank_results


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    _, baseline, requests = paired.source_data()
    root = PATHS.runs / EXPERIMENT
    offline = root / args.offline
    source = json.loads((offline / 'manifest.json').read_text(encoding='utf-8'))
    cohort = source['iids'][args.offset:] if args.count is None else source['iids'][args.offset:args.offset + args.count]
    if not cohort or (args.count is not None and len(cohort) != args.count):
        raise ValueError('Expected the requested number of frozen cases')
    cases = {row['iid']: row for row in rows(offline / 'rows.jsonl') if row['iid'] in cohort}
    if set(cases) != set(cohort) or not (offline / 'summary.json').exists():
        raise ValueError('The offline paired run must be complete')
    context = source['context']
    out = root / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    frozen = {'iids': cohort, 'model': rank.MODEL, 'source': args.offline, 'arms': list(LIVE_ARMS),
              'context': context, 'model_tools': 0}
    if manifest.exists() and frozen != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Live resume options differ from the frozen cohort')
    if not manifest.exists():
        save(manifest, frozen)
    prior = PATHS.runs / '015-curaloc-innovations'
    earlier = [*rank.EARLIER, prior / '20261116-live-paired24', prior / '20261116-live-expansion-paired24']
    previous = root / '20261116-live-stitch-paired24'
    if previous != out and (previous / 'summary.json').exists():
        earlier.append(previous)
    for path in (rank.RUNS / paired.SOURCE, *earlier, out):
        rank.confirm_ledger(path)
    known = rank.existing_ranks(baseline, requests, cohort, earlier)
    saved = defaultdict(dict)
    for row in rows(out / 'arms.jsonl'):
        saved[row['iid']][row['arm']] = row
        known.setdefault((row['iid'], row['prompt_sha256']), {**row, 'reply_from': f'same_prompt:{row["arm"]}'})
    complete = {row['iid']: row['arms'] for row in rows(out / 'rows.jsonl')}
    pending = [iid for iid in cohort if iid not in complete]

    def payload(iid, arm):
        record = cases[iid]['source'][arm]
        digest = record['prompt_sha256']
        text = cases[iid]['live_inputs']['prompts'][digest]
        if paired.fingerprint(text) != digest:
            raise ValueError(f'Offline prompt differs for {iid}/{arm}')
        return digest, text, record['sids']

    if args.preflight:
        new = {(iid, digest) for iid in pending for arm in LIVE_ARMS if arm not in saved[iid]
               if (iid, (digest := payload(iid, arm)[0])) not in known}
        changed = sum(payload(iid, '20_stitch')[0] != payload(iid, 'flat_relations')[0] for iid in cohort)
        print(f'{len(cohort)} pairs, {changed} grouped prompts differ, {len(new)} new HTTP requests before retries', flush=True)
        return

    env = rank.load_env()
    url = urlsplit(env['LLM_BASE_URL'])
    if (url.scheme, url.hostname, env.get('LLM_MODEL')) != ('https', 'api.siliconflow.cn', rank.MODEL):
        raise ValueError('Expected SiliconFlow China and Qwen3-8B')
    with rank.openai.OpenAI(base_url=env['LLM_BASE_URL'], api_key=env['LLM_API_KEY'], max_retries=0,
                            timeout=rank.openai.Timeout(300, connect=15)) as client:
        transport = rank.Transport(out, context, 0, client, full=True)
        while pending:
            retry = []
            for iid in pending:
                try:
                    for arm in LIVE_ARMS:
                        digest, text, shown = payload(iid, arm)
                        if arm in saved[iid]:
                            if saved[iid][arm]['prompt_sha256'] != digest:
                                raise ValueError(f'Rank checkpoint differs for {iid}/{arm}')
                            continue
                        source = known.get((iid, digest))
                        if source is None:
                            request_id = f'{iid}/{arm}'
                            ordered = transport.request(request_id, 'rank', text, lambda reply: rank_results(reply, shown))
                            event = next(e for e in reversed(transport.finished) if e['iid'] == request_id and e['status'] == 'ok')
                            selected = [cases[iid]['live_inputs']['symbols'][str(sid)] for sid in ordered]
                            source = {'functions': [(path, name) for path, name, kind in selected if kind in ('method', 'function')],
                                      'files': list(dict.fromkeys(path for path, _, _ in selected)),
                                      'usage': {key: event[key] for key in ('prompt_tokens', 'completion_tokens')},
                                      'reply_from': 'new'}
                        row = {key: source[key] for key in ('functions', 'files', 'usage', 'reply_from')}
                        row.update(iid=iid, arm=arm, prompt_sha256=digest)
                        append(out / 'arms.jsonl', row)
                        saved[iid][arm] = row
                        known.setdefault((iid, digest), {**row, 'reply_from': f'same_prompt:{arm}'})
                except rank.RetryIssue as exc:
                    append(out / 'pending.jsonl', {'iid': iid, 'error': str(exc)})
                    retry.append(iid)
                else:
                    complete[iid] = saved[iid]
                    append(out / 'rows.jsonl', {'iid': iid, 'arms': complete[iid]})
                    if len(complete) % 8 == 0 or len(complete) == len(cohort):
                        print(f'{len(complete)}/{len(cohort)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
                memguard.check(RSS_LIMIT, iid)
            if retry and len(retry) == len(pending) and transport.next_request <= time.monotonic():
                time.sleep(10)
            pending = retry
    if set(complete) != set(cohort) or any(set(arms) != set(LIVE_ARMS) for arms in complete.values()):
        raise ValueError('Expected a valid ranking in every arm')
    rank.COMPARISONS.update({'20_stitch': 'flat_relations', 'flat_relations': 'bm25'})
    rank.score(complete, LIVE_ARMS, out, transport.finished)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--offline', required=True)
    parser.add_argument('--count', type=int)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args()
    if (any(Path(name).name != name or name in ('.', '..') for name in (args.run_id, args.offline))
            or (args.count is not None and args.count < 1) or args.offset < 0):
        parser.error('Expected run-directory names, a positive count and a nonnegative offset')
    run(args)
