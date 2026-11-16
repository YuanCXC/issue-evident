"""Run matched source-planning and prompt-packing controls on the frozen 24 pairs."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import gc
import gzip
import json
import math
from pathlib import Path
import sqlite3
import statistics

from rank import PATHS, RSS_LIMIT, Transport, Repository, append, issue_batch, load_gold, memguard, paired, replay, rows, save
from curaloc import evidence_order, final_prompt, json_object, ranked_files
from mechanisms import SkeletonView, Sources, terms


def new_blocks(sources, issue, available, shown):
    sids = [*shown, *available]
    docs = {sid: terms(sources.repo.source_window(sid)) for sid in sids}
    counts = Counter(term for doc in docs.values() for term in doc)
    query = terms(issue) & counts.keys()
    weights = {term: math.log1p(len(sids) / counts[term]) for term in query}

    def weight(tokens):
        return sum(weights[term] for term in sorted(tokens))

    priority = {sid: i for i, sid in enumerate(available)}
    relevant = sorted(available, key=lambda sid: (-weight(docs[sid] & query), priority[sid]))[:2]
    covered = set().union(*(docs[sid] for sid in shown))
    picks, gains = [], []
    total = weight(query) or 1
    for _ in range(min(2, len(available))):
        def novelty(sid):
            return weight((docs[sid] & query) - covered)

        sid = max((sid for sid in available if sid not in picks), key=lambda sid: (novelty(sid), -priority[sid]))
        gains.append(novelty(sid) / total)
        covered.update(docs[sid])
        picks.append(sid)
    stop = next((i for i, gain in enumerate(gains) if gain < 0.05), len(gains))
    return relevant, picks, stop


def plan_variants(repo, issue, cached, original, requests, estimator):
    iid = original['iid']
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    admitted = repo.admit(paths)
    plan = json_object(requests[iid, 'plan']['text'])
    ordered, starts, assessments = evidence_order(repo, plan, admitted)

    def render(sids, view=repo, cap=None):
        fits = (lambda text: estimator.fits('rank', text)) if cap is None else (lambda text: estimator.estimate(text) <= cap)
        return final_prompt(issue, view, plan, sids, starts, assessments, fits)

    original_prompt, shown = render(ordered)
    if paired.fingerprint(original_prompt) != requests[iid, 'rank']['prompt_sha256']:
        raise ValueError(f'Frozen baseline mismatch for {iid}')
    present = set(paired.function_keys(repo, shown))
    available = [sid for sid in paired.bm25_sids(repo, admitted, cached) if paired.sid_key(repo, sid) not in present]
    sources = Sources(repo)
    bm25_prompt, bm25_shown = render([*shown, *available[:2]])
    static, marginal, stop = new_blocks(sources, issue, available, shown)
    variants = {'original': (original_prompt, shown), 'bm25': (bm25_prompt, bm25_shown)}
    for name, selection in [('lexical', static), ('marginal', marginal), ('marginal_one', marginal[:1]),
                            ('stop', marginal[:stop])]:
        variants[name] = render([*shown, *selection])

    full_estimate = estimator.estimate(bm25_prompt)
    # Guarantee that both full-block packing arms can preserve the first planned block.
    cap = max(int(0.8 * full_estimate), estimator.estimate(render(bm25_shown[:1])[0]))
    variants['prefix'] = render(bm25_shown, cap=cap)
    packed = bm25_shown[:1]
    query = terms(issue)
    covered = terms(repo.source_window(packed[0]))
    remaining = bm25_shown[1:]
    pack_terms = {sid: terms(repo.source_window(sid)) for sid in remaining}
    while remaining:
        baseline = estimator.estimate(render(packed, cap=cap)[0])
        offered = []
        for sid in remaining:
            prompt, checked = render([*packed, sid], cap=cap)
            if checked[-1] == sid:
                utility = len((pack_terms[sid] & query) - covered) / max(1, estimator.estimate(prompt) - baseline)
                offered.append((utility, -bm25_shown.index(sid), sid))
        if not offered:
            break
        sid = max(offered)[-1]
        packed.append(sid)
        covered.update(pack_terms[sid])
        remaining.remove(sid)
    variants['packed'] = render(packed, cap=cap)

    seed = {sid: frame[1] for sid in bm25_shown if (frame := sources.skeleton(sid, set(), set())) is not None}
    skeleton_prompt, skeleton_shown = render(bm25_shown, SkeletonView(sources, seed))
    if skeleton_shown != bm25_shown:
        raise ValueError(f'Skeleton mismatch for {iid}')
    progressive_cap = max(int(0.8 * full_estimate), estimator.estimate(skeleton_prompt))
    static_order = list(seed)
    anchors = {sid: terms(repo.source_window(sid)) - terms(sources.text(sid, seed[sid])) for sid in seed}
    priority = {sid: i for i, sid in enumerate(static_order)}
    selective_order = sorted(seed, key=lambda sid: (-len(anchors[sid] & query), priority[sid]))
    expanded = {'skeleton': (skeleton_prompt, skeleton_shown)}
    views = {'skeleton': seed}
    for name, order in [('plan_expansion', static_order), ('query_expansion', selective_order)]:
        selected = dict(seed)
        for sid in order:
            offer = {candidate: lines for candidate, lines in selected.items() if candidate != sid}
            _, checked = render(bm25_shown, SkeletonView(sources, offer), cap=progressive_cap)
            if checked == bm25_shown:
                selected = offer
        expanded[name] = render(bm25_shown, SkeletonView(sources, selected), cap=progressive_cap)
        views[name] = selected
    return {**variants, **expanded}, views, sources, cap, progressive_cap, stop


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, requests = paired.source_data()
    iids = paired.choose_tasks(baseline, requests, 24)
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cache = {record['iid']: record for record in map(json.loads, stream) if record['iid'] in issues}
    if any(cache[iid]['snapshot_id'] != snapshots[iid] for iid in iids):
        raise ValueError('Mismatched BM25 snapshot')
    targets = load_gold(iids)
    anchors = replay.edit_anchors(set(iids))
    out = PATHS.runs / replay.EXPERIMENT / run_id
    out.mkdir(parents=True, exist_ok=True)
    frozen = {'iids': iids, 'source': paired.SOURCE, 'packing_fraction': 0.8, 'stop_gain_threshold': 0.05,
              'new_requests': 0, 'context': original['context_estimate']}
    manifest = out / 'manifest.json'
    if manifest.exists() and frozen != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Resume parameters differ')
    if not manifest.exists():
        save(manifest, frozen)
    saved = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    estimator = Transport(out, frozen['context'], 0, None, full=True)
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for iid in iids:
            if iid in saved:
                continue
            issue = issues[iid]
            repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
            try:
                trial, views, sources, cap, progressive_cap, stop = plan_variants(
                    repo, issue['problem_statement'], cache[iid], baseline[iid], requests, estimator)
                row = replay.evaluate_case(iid, trial, sources, [], views,
                                           {'cap': cap, 'progressive_cap': progressive_cap, 'extra_before_stop': stop},
                                           targets[iid], anchors[iid], estimator)
                append(out / 'rows.jsonl', row)
                saved[iid] = row
            finally:
                del repo
                if 'sources' in locals():
                    del sources
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if len(saved) % 8 == 0 or len(saved) == len(iids):
                print(f'{len(saved)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    if set(saved) != set(iids):
        raise ValueError('Unexpected checkpoint tasks')
    result = {}
    for name in next(iter(saved.values()))['arms']:
        arm = [row['arms'][name] for row in saved.values()]
        result[name] = {'targets': sum(row['coverage'] for row in arm),
                        'complete': sum(bool(item['targets']) and item['targets'] == row['coverage']
                                        for item, row in zip(saved.values(), arm)),
                        'median_tokens': statistics.median(row['input_estimate'] for row in arm),
                        'median_blocks': statistics.median(row['blocks'] for row in arm)}
        if name in next(iter(saved.values()))['anchors_retained']:
            result[name]['edit_anchors_retained'] = sum(row['anchors_retained'][name] for row in saved.values())
    save(out / 'summary.json', {'tasks': len(saved), 'model_calls': 0, 'arms': result,
                               'full_source_edit_anchors': sum(row['edit_anchors_in_bm25_windows'] for row in saved.values()),
                               'extra_before_stop': dict(Counter(row['diagnostics']['extra_before_stop'] for row in saved.values()))})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
