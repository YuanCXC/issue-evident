"""078 zero-call: what the stage's stated inputs actually cost, and what they contain.

The stage is: from the ten already-read files, the issue, and static structures, have the model
predict or plan which five files to read next.

067 already tested a version of this - model reads s4_calls SKELETONS of the ten seeds and
free-names up to five paths - and scored 0/42. But 068 showed the target is resolvable from a
skeleton in only 10/42 tasks, so that run measured an input ceiling, not the model.

This measures the substitution: full source of the ten seeds instead of skeletons.

  T1 full-source token cost of the ten seeds, per task, and how often it fits a cap
  T2 how much of the target's implementation is actually VISIBLE from the seeds:
       - does a seed call a symbol defined in the target file?
       - does a seed import the target module directly?
       - is the target one import hop away
     This is the information the model would have to reason over.
  T3 the frontier: symbols the seeds call whose definition is NOT among the seeds.
     That is the concrete set a plan would have to choose from.

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov078", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/078-stage-inputs/20261121-seeds42"
CAPS = (22000, 32000, 64000)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            targets = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                # T1: full source cost
                source_chars = sum(len(repo.source.get(p, "")) for p in seeds)
                # T2: what the seeds expose about each target
                seed_set = set(seeds)
                target_symbols = {}
                for t in targets:
                    target_symbols[t] = {(s.name.rsplit(".", 1)[-1]) for s in
                                         (repo.symbols[sid] for sid in repo.by_file.get(t, []))
                                         if s.kind in ("function", "method", "class")}
                # direct import of the target module from any seed
                imported = {t: 0 for t in targets}
                # a seed call naming a symbol defined in the target
                call_hits = {t: 0 for t in targets}
                for p in seeds:
                    for sid in repo.by_file.get(p, []):
                        for callee in repo.raw_calls.get(sid, ()):
                            last = callee.rsplit(".", 1)[-1]
                            for t in targets:
                                if last in target_symbols[t]:
                                    call_hits[t] += 1
                # frontier: callees referenced by seeds whose only definition lies outside seeds
                frontier = set()
                for p in seeds:
                    for sid in repo.by_file.get(p, []):
                        for callee in repo.raw_calls.get(sid, ()):
                            last = callee.rsplit(".", 1)[-1]
                            owners = set()
                            for q, sids in repo.by_file.items():
                                for qid in sids:
                                    if repo.symbols[qid].name.rsplit(".", 1)[-1] == last:
                                        owners.add(q)
                            if owners and not (owners & seed_set):
                                frontier.add(last)
                reachable_frontier = [s for s in frontier
                                      if any(s in target_symbols[t] for t in targets)]
                rows.append({
                    "iid": iid, "seeds": len(seeds), "targets": targets,
                    "seed_source_chars": source_chars,
                    "seed_source_tokens_est": round(source_chars / 3.7),
                    "seed_source_bytes": sum(len(repo.source.get(p, "").encode()) for p in seeds),
                    "target_symbol_count": {t: len(target_symbols[t]) for t in targets},
                    "seed_calls_target_symbol": call_hits,
                    "frontier_symbols": len(frontier),
                    "frontier_names_target": reachable_frontier[:20],
                    "frontier_contains_target_symbol": bool(reachable_frontier),
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} chars={source_chars} "
                      f"frontier={len(frontier)} rss={memguard.rss_mb():.0f}MiB", flush=True)
    chars = [r["seed_source_chars"] for r in rows]
    tokens = [r["seed_source_tokens_est"] for r in rows]
    summary = {
        "tasks": len(rows),
        "seed_full_source": {"chars_median": statistics.median(chars), "chars_max": max(chars),
                             "tokens_median": statistics.median(tokens), "tokens_max": max(tokens),
                             "total_tokens": sum(tokens)},
        "fits": {str(c): sum(1 for x in tokens if x <= c) for c in CAPS},
        "frontier": {"median": statistics.median([r["frontier_symbols"] for r in rows]),
                     "max": max(r["frontier_symbols"] for r in rows),
                     "contains_target_symbol_tasks": sum(1 for r in rows if r["frontier_contains_target_symbol"])},
        "seed_calls_target_symbol_tasks": sum(
            1 for r in rows if any(v > 0 for v in r["seed_calls_target_symbol"].values())),
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()