"""082 zero-call: how much of the 079/081 candidate set could never be the answer?

Established before this run (061/063): the measurement population is the 42 S1-missed
tasks, each with exactly one gold file, and every gold file sits inside S1 ranks 11-300.
That was verified to define the pool.

079 built its frontier from seed call edges with no reference to S1, and 081 used the
same construction as its candidate set. If a candidate is outside ranks 11-300, then for
this population it cannot be the target: it is dead weight that a five-slot answer can
never use. 079 nonetheless described the channel as reaching "files S1 never ranked".

Two things to settle, both from frozen artifacts, no model calls:

  A. how much dead weight the candidate sets carried
  B. whether the hits were files S1 never ranked, or files S1 ranked deep

The distinction matters for the mechanism story: "reaches unseen files" and "promotes
deep-ranked files" are different claims, and only the second is possible if every gold
is inside the pool.

No model calls, no snapshot loading: this needs only the S1 ranking and the frozen 081
inputs and replies.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov082", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
RUN081 = ROOT / "runs/s2-recovery/081-seed-neighborhood/20261121-run42"
STATS = ROOT / "runs/s2-recovery/080-centrality-baseline/20261121-seeds42/stats-cache.sqlite3"
OUT = ROOT / "runs/s2-recovery/082-pool-boundary/20261121-audit42"
POOL_FROM, POOL_TO = 11, 300


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    rows081 = {r["iid"]: r for r in coverage.read_rows(RUN081 / "rows.jsonl")}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"])
                      if g not in set(seeds)][0]
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            four = coverage.four_routes(*stats, coverage.tokenize_text(issues[iid]["problem_statement"]))
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            position = {p: i + 1 for i, p in enumerate(ranking)}
            record = json.loads((RUN081 / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
            candidates = record["candidates"]
            outside = [c for c in candidates if not (POOL_FROM <= position.get(c["path"], 10 ** 9) <= POOL_TO)]
            inside = [c for c in candidates if (POOL_FROM <= position.get(c["path"], 10 ** 9) <= POOL_TO)]
            # the target's own S1 rank and its rank in the PageRank-ordered candidate list
            target_s1 = position.get(target)
            target_prior = next((c["prior"] for c in candidates if c["path"] == target), None)
            # with the dead weight removed, where does the target sit?
            target_prior_filtered = next((i + 1 for i, c in enumerate(inside) if c["path"] == target), None)
            hit_arms = {arm: bool(rows081[iid]["arms"][arm]["hit"]) for arm in ("edges", "paths")}
            rows.append({
                "iid": iid, "target": target,
                "target_s1_rank": target_s1,
                "target_in_pool": bool(target_s1 is not None and POOL_FROM <= target_s1 <= POOL_TO),
                "candidates": len(candidates),
                "in_pool": len(inside), "out_of_pool": len(outside),
                "target_prior_pagerank": target_prior,
                "target_prior_pool_filtered": target_prior_filtered,
                "hits": hit_arms,
                "out_of_pool_examples": [c["path"] for c in outside[:5]],
                "target_is_outside": any(c["path"] == target for c in outside),
            })
            if n == 1 or n % 10 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} s1={target_s1} cand={len(candidates)} "
                      f"out={len(outside)}", flush=True)

    ranks = [r["target_s1_rank"] for r in rows if r["target_s1_rank"]]
    buckets = {"11-20": 0, "21-50": 0, "51-100": 0, "101-300": 0, ">300": 0}
    for rank in ranks:
        key = ("11-20" if rank <= 20 else "21-50" if rank <= 50 else
               "51-100" if rank <= 100 else "101-300" if rank <= 300 else ">300")
        buckets[key] += 1
    total_cand = sum(r["candidates"] for r in rows)
    total_out = sum(r["out_of_pool"] for r in rows)
    hit_rows = [r for r in rows if r["hits"]["edges"] or r["hits"]["paths"]]
    summary = {
        "tasks": len(rows),
        "A_dead_weight": {
            "candidates_total": total_cand,
            "out_of_pool_total": total_out,
            "out_of_pool_share": round(total_out / max(1, total_cand), 4),
            "out_of_pool_median_per_task": statistics.median([r["out_of_pool"] for r in rows]),
            "out_of_pool_max_per_task": max(r["out_of_pool"] for r in rows),
            "tasks_with_any_outside": sum(1 for r in rows if r["out_of_pool"]),
            "any_task_whose_target_is_outside": sum(1 for r in rows if r["target_is_outside"]),
        },
        "B_target_s1_rank": {
            "all_in_pool": all(r["target_in_pool"] for r in rows),
            "median": statistics.median(ranks),
            "min": min(ranks), "max": max(ranks),
            "buckets": buckets,
        },
        "C_hits_are_promoted_not_unseen": {
            "hit_tasks": len(hit_rows),
            "hit_target_s1_ranks": sorted(r["target_s1_rank"] for r in hit_rows),
            "hit_median_s1_rank": statistics.median([r["target_s1_rank"] for r in hit_rows])
            if hit_rows else None,
        },
        "D_pool_filtered_candidates": {
            "median_size": statistics.median([r["in_pool"] for r in rows]),
            "min_size": min(r["in_pool"] for r in rows),
            "tasks_with_zero": sum(1 for r in rows if r["in_pool"] == 0),
            "target_prior_median_raw": statistics.median(
                [r["target_prior_pagerank"] for r in hit_rows]) if hit_rows else None,
            "target_prior_median_filtered": statistics.median(
                [r["target_prior_pool_filtered"] for r in hit_rows
                 if r["target_prior_pool_filtered"]]) if hit_rows else None,
        },
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
