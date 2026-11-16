"""Replay first-priority CuraLoc innovations with matched controls."""
from __future__ import annotations

import argparse
from contextlib import closing
import gc
import gzip
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys

from unidiff import PatchSet

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'experiments/012-curaloc/code'))

from run import PATHS, RSS_LIMIT, Transport, append, issue_batch, lite_ids, load_gold, memguard, rows, save
from curaloc import F, T, Repository, evidence_order, final_prompt, json_object, ranked_files
from mechanisms import EXTRA, SKELETON_LINES, Allocation, SkeletonView, Sources, terms
from pool import _is_test_path, tokenize_text


spec = spec_from_file_location('curaloc_evidence', ROOT / 'experiments/013-curaloc-evidence/run.py')
paired = module_from_spec(spec)
spec.loader.exec_module(paired)
EXPERIMENT = '015-curaloc-innovations'
ARMS = ('original', 'bm25', 'pooled', 'covered', 'feedback', 'static_admit', 'call_admit', 'binding_admit',
        'covered_static', 'covered_binding', 'prefix_skeleton', 'static_skeleton', 'focused_skeleton')


def distinct_sids(repo, sids):
    first = {}
    for sid in sids:
        first.setdefault(paired.sid_key(repo, sid), sid)
    return list(first.values())


def variants(repo, issue, cached, base, requests, transport):
    iid = base['iid']
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    admitted = repo.admit(paths)
    plan = json_object(requests[iid, 'plan']['text'])
    evidence, starts, assessments = evidence_order(repo, plan, admitted)
    fits = lambda prompt: transport.fits('rank', prompt)

    def render(sids, view=repo):
        return final_prompt(issue, view, plan, sids, starts, assessments, fits)

    original, shown = render(evidence)
    as_lists = lambda sids: [list(key) for key in paired.function_keys(repo, sids)]
    if (paired.fingerprint(original) != requests[iid, 'rank']['prompt_sha256']
            or as_lists(shown) != base['visible_functions'] or as_lists(admitted) != base['admitted_functions']):
        raise ValueError(f'Historical replay differs for {iid}')

    sources = Sources(repo)
    shown_keys = set(map(tuple, base['visible_functions']))
    available = [sid for sid in paired.bm25_sids(repo, admitted, cached) if paired.sid_key(repo, sid) not in shown_keys]
    included = set(admitted)
    admitted_keys = set(map(tuple, base['admitted_functions']))
    excluded = [sid for path in paths[T:F] if not _is_test_path(path) for sid in repo.by_file[path]
                if sid not in included and repo.symbols[sid].kind in ('method', 'function')]
    excluded = [sid for sid in excluded if paired.sid_key(repo, sid) not in admitted_keys]
    static_admit = paired.bm25_sids(repo, excluded, cached)[:EXTRA]
    eligible = distinct_sids(repo, [*paired.bm25_sids(repo, excluded, cached), *excluded])
    linked, bound = sources.reopening(shown, eligible, issue)
    # Use the same fallback and at most the same number of slots in each admission arm.
    # Prioritization uses graph relations only when observed inside the original source window.
    call_admit = distinct_sids(repo, [*linked, *static_admit])[:EXTRA]
    binding_admit = distinct_sids(repo, [*bound, *static_admit])[:EXTRA]
    allocation = Allocation(sources, issue, plan, [*shown, *available])
    pooled, covered, feedback = (allocation.ranked(available, shown, strategy)
                                 for strategy in ('pooled', 'frozen', 'adaptive'))
    bm25 = available[:EXTRA]
    selections = {
        'bm25': bm25, 'pooled': pooled, 'covered': covered, 'feedback': feedback,
        'static_admit': static_admit, 'call_admit': call_admit, 'binding_admit': binding_admit,
        'covered_static': [*covered[:1], *static_admit[:1]] if static_admit else covered,
        'covered_binding': [*covered[:1], *binding_admit[:1]] if binding_admit else covered,
    }
    trial = {'original': (original, shown)}
    trial.update({name: render([*shown, *sids]) for name, sids in selections.items()})

    # Keep identical symbol order in the compression arms. Evaluate only the full-source B prefix.
    focus_terms = terms(issue)
    cues = set(tokenize_text(issue))
    frames = {sid: sources.skeleton(sid, focus_terms, cues) for sid in trial['bm25'][1]}
    skeletons = {name: {sid: frame[i] for sid, frame in frames.items() if frame is not None}
                 for i, name in enumerate(ARMS[-3:])}
    for name, selected in skeletons.items():
        trial[name] = render(trial['bm25'][1], SkeletonView(sources, selected))
        if trial[name][1] != trial['bm25'][1]:
            raise ValueError(f'Compression changed the symbol set for {iid}/{name}')
    return trial, sources, admitted, skeletons, {
        'requirements': len(allocation.requirements), 'out_of_pool_calls': len(linked), 'bound_calls': len(bound),
        'changed_second_check': len(covered) == EXTRA and covered[1] != feedback[1],
        'recovered_admission': {name: as_lists(sids) for name, sids in selections.items()
                                if name in ('static_admit', 'call_admit', 'binding_admit')},
    }


def edit_anchors(iids):
    """Read old-source edit locations for evaluation after selections are frozen."""
    result = {}
    for row in rows(PATHS.issues_jsonl):
        iid = row['instance_id']
        if iid not in iids:
            continue
        paths = result[iid] = {}
        for patched in PatchSet(row['patch']):
            anchors = paths.setdefault(patched.path, set())
            for hunk in patched:
                deleted = [line.source_line_no for line in hunk if line.is_removed]
                anchors.update(deleted)
                preceding = None
                pending_insert = False
                for line in hunk:
                    if line.is_added and not deleted:
                        if preceding is not None:
                            anchors.add(preceding)
                        else:
                            pending_insert = True
                    if line.is_context:
                        preceding = line.source_line_no
                        if pending_insert:
                            anchors.add(preceding)
                            pending_insert = False
    return result


def evaluate_case(iid, trial, sources, admitted, skeletons, diagnostics, gold, anchors, transport):
    targets = gold.key_set()
    symbols = sources.symbols
    windows = {}
    for sid in trial['bm25'][1]:
        sym = symbols[sid]
        if (sym.path, sym.name) in targets:
            lines = {line for line in anchors.get(sym.path, ()) if sym.start <= line <= sym.end}
            windows[sid] = lines & set(sources.window(sid))
    # Count unique (path, qualified symbol, old line) anchors retained by each arm.
    anchor_counts = {}
    for name, selections in skeletons.items():
        retained = {(symbols[sid].path, symbols[sid].name, line) for sid, lines in windows.items()
                    for line in lines & set(selections.get(sid, sources.window(sid)))}
        anchor_counts[name] = len(retained)
    full_anchors = {(symbols[sid].path, symbols[sid].name, line) for sid, lines in windows.items() for line in lines}
    return {
        'iid': iid, 'targets': gold.m, 'edit_anchors_in_bm25_windows': len(full_anchors),
        'anchors_retained': anchor_counts, 'diagnostics': diagnostics,
        'admitted_hits': len(targets & set(paired.function_keys(sources.repo, admitted))),
        'arms': {name: {'coverage': len(targets & set(paired.function_keys(sources.repo, shown))),
                        'blocks': len(shown), 'input_estimate': transport.estimate(prompt),
                        'prompt_sha256': paired.fingerprint(prompt), 'sids': shown,
                        'new_functions': paired.function_keys(sources.repo, [sid for sid in shown if sid not in trial['original'][1]])}
                 for name, (prompt, shown) in trial.items()},
    }


def summarize(results, manifests):
    function_rows = [row for row in results if row['targets']]
    multi = [row for row in function_rows if row['targets'] > 1]
    full_anchors = sum(row['edit_anchors_in_bm25_windows'] for row in results)

    def compare(name, control):
        deltas = [row['arms'][name]['coverage'] - row['arms'][control]['coverage'] for row in function_rows]
        wins, losses = sum(delta > 0 for delta in deltas), sum(delta < 0 for delta in deltas)
        discordant = wins + losses
        pvalue = min(1, 2 * sum(math.comb(discordant, i) for i in range(min(wins, losses) + 1)) / 2**discordant)
        return {'gained': wins, 'lost': losses, 'tied': len(deltas) - discordant, 'sign_test_p': pvalue,
                'macro_delta': statistics.mean(delta / row['targets'] for delta, row in zip(deltas, function_rows)),
                'same_prompt': sum(row['arms'][name]['prompt_sha256'] == row['arms'][control]['prompt_sha256']
                                   for row in results),
                'median_token_delta': statistics.median(row['arms'][name]['input_estimate'] - row['arms'][control]['input_estimate']
                                                        for row in results)}

    arms = {}
    for name in ARMS:
        hits = [row['arms'][name]['coverage'] for row in function_rows]
        arms[name] = {
            'targets_covered': sum(hits),
            'all_targets_covered': sum(n == row['targets'] for n, row in zip(hits, function_rows)),
            'all_multi_targets_covered': sum(row['arms'][name]['coverage'] == row['targets'] for row in multi),
            'macro_source_coverage': statistics.mean(n / row['targets'] for n, row in zip(hits, function_rows)),
            'median_estimated_input_tokens': statistics.median(row['arms'][name]['input_estimate'] for row in results),
            'median_blocks': statistics.median(row['arms'][name]['blocks'] for row in results),
            'vs_original': compare(name, 'original'), 'vs_bm25': compare(name, 'bm25'),
        }
    return {
        'tasks': len(results), 'function_tasks': len(function_rows), 'multi_tasks': len(multi),
        'function_targets': sum(row['targets'] for row in results), 'new_model_calls': 0,
        'existing_bm25_cache_tasks': manifests['cached_tasks'],
        'original_candidate_coverage': sum(row['admitted_hits'] == row['targets'] for row in function_rows),
        'diagnostics': {
            'multiple_requirements': sum(row['diagnostics']['requirements'] > 1 for row in results),
            'has_out_of_pool_calls': sum(bool(row['diagnostics']['out_of_pool_calls']) for row in results),
            'has_bound_calls': sum(bool(row['diagnostics']['bound_calls']) for row in results),
            'changed_second_check': sum(row['diagnostics']['changed_second_check'] for row in results),
        },
        'arms': arms, 'direct_pairs': {name: compare(name, control) for name, control in [
            ('covered', 'pooled'), ('feedback', 'covered'), ('call_admit', 'static_admit'),
            ('binding_admit', 'static_admit'), ('covered_binding', 'covered_static')]},
        'source_edit_anchors': {'full_source': full_anchors, **{
            name: sum(row['anchors_retained'][name] for row in results) for name in ARMS[-3:]}},
    }


def run(args):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, requests = paired.source_data()
    iids = lite_ids() if args.limit is None else paired.choose_tasks(baseline, requests, args.limit)
    if len(baseline) != 300 or not set(iids) <= baseline.keys():
        raise ValueError('Expected completed historical Lite 300 rows')
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cached = {row['iid']: row for row in map(json.loads, stream) if row['iid'] in issues}
    if set(cached) != set(iids) or any(cached[iid]['snapshot_id'] != snapshots[iid] for iid in cached):
        raise ValueError(f'Missing or mismatched frozen BM25 rows: {sorted(set(iids) - cached.keys())}')
    out = PATHS.runs / EXPERIMENT / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    frozen = {'iids': iids, 'source': paired.SOURCE, 'arms': list(ARMS), 'context': original['context_estimate'],
              'extra_blocks': EXTRA, 'skeleton_target_line_cap': SKELETON_LINES, 'cached_tasks': len(cached),
              'mechanisms_sha256': sha256(Path(__file__).with_name('mechanisms.py').read_bytes()).hexdigest(),
              'runner_sha256': sha256(Path(__file__).read_bytes()).hexdigest()}
    if manifest.exists():
        if frozen != json.loads(manifest.read_text(encoding='utf-8')):
            raise ValueError('Saved replay differs from frozen experiment')
    else:
        save(manifest, frozen)
    estimator = Transport(out, frozen['context'], 0, None, full=True)
    saved = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    if not saved.keys() <= issues.keys():
        raise ValueError('Saved rows differ from frozen cohort')
    gold = load_gold(iids)
    anchors = edit_anchors(set(issues))
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for iid in iids:
            if iid in saved:
                continue
            issue = issues[iid]
            repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
            try:
                trial, sources, admitted, skeletons, diagnostics = variants(
                    repo, issue['problem_statement'], cached[iid], baseline[iid], requests, estimator)
                result = evaluate_case(iid, trial, sources, admitted, skeletons, diagnostics, gold[iid], anchors[iid], estimator)
                append(out / 'rows.jsonl', result)
                saved[iid] = result
            finally:
                del repo
                if 'sources' in locals():
                    del sources
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if len(saved) % 25 == 0 or len(saved) == len(iids):
                print(f'{len(saved)}/{len(iids)} rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    save(out / 'summary.json', summarize(list(saved.values()), frozen))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--limit', type=int)
    options = parser.parse_args()
    if (Path(options.run_id).name != options.run_id or options.run_id in ('.', '..')
            or (options.limit is not None and not 1 <= options.limit <= 300)):
        parser.error('Expected a directory name and a task count between 1 and 300')
    run(options)
