"""108 zero-call: which part of the frozen stage survives without the model single list?

The stage is now frozen as: S1 (four routes + model single list) gives files 1-10 as the start
and files 11-300 as the candidate pool; the补查 stage picks 5 of those for downstream function
localisation. The comparison runs only at the补查 stage, and the directed-import ordering is the
zero-call reference.

That framing changes what the missing R5 route actually breaks. Files 1-10 are the start, and
the配向 import reference reads S1 only as a read-only ordering input. So this measures:

  1. how much of the 1-10 start set changes when R5 is absent  (bounds the start-point error)
  2. how much of the 11-300 pool changes when R5 is absent     (bounds the pool error)
  3. whether the directed-import frontier itself depends on R5 (it does not: it is built from
     the seeds' imports, and only its ordering uses S1)

Numbers come from the 42 design tasks where both variants exist, plus the 299-task reading for
the top-10 comparison. No model calls.
"""
from __future__ import annotations

import gc
import json
import sqlite3
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util

import memguard

spec = importlib.util.spec_from_file_location(
    "cov108", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

OUT = ROOT / "runs/s2-recovery/108-stage-scope/20261123-scope"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
STATS = OUT / "stats-cache.sqlite3"
SEEDS = 10
POOL_END = 300


def main():
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"]
                 for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    iids = sorted(frozen)

    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files "
                      "(version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(iids, 1):
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            five = coverage.analysis.rrf(
                four + [coverage.analysis.clean(singles[iid]["files"])])
            four_only = coverage.analysis.rrf(four)
            gold = set(frozen[iid]["gold_files"])

            s5, s4 = set(five[:SEEDS]), set(four_only[:SEEDS])
            p5, p4 = set(five[SEEDS:POOL_END]), set(four_only[SEEDS:POOL_END])
            rows.append({
                "iid": iid,
                "start_same": len(s5 & s4),
                "start_identical": s5 == s4,
                "pool_overlap": len(p5 & p4),
                "pool_jaccard": round(len(p5 & p4) / max(1, len(p5 | p4)), 4),
                "gold_in_start_five": bool(gold & s5),
                "gold_in_start_four": bool(gold & s4),
                "gold_in_pool_five": bool(gold & p5),
                "gold_in_pool_four": bool(gold & p4),
            })
            del stats, four, five, four_only
            gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 50 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} start_same={rows[-1]['start_same']} "
                      f"pool_j={rows[-1]['pool_jaccard']} rss={memguard.rss_mb():.0f}MiB",
                      flush=True)

    def stat(key):
        vals = [r[key] for r in rows]
        return {"mean": round(sum(vals) / len(vals), 3) if isinstance(vals[0], float) else
                round(sum(vals) / len(vals), 3), "min": min(vals), "max": max(vals),
                "total": sum(vals) if isinstance(vals[0], bool) else None}

    summary = {
        "tasks": len(rows),
        "start_set": {
            "tasks_with_identical_start": sum(1 for r in rows if r["start_identical"]),
            "mean_overlap_of_10": round(sum(r["start_same"] for r in rows) / len(rows), 2),
            "min_overlap": min(r["start_same"] for r in rows),
        },
        "pool_11_300": {
            "mean_overlap": round(sum(r["pool_overlap"] for r in rows) / len(rows), 1),
            "mean_jaccard": round(sum(r["pool_jaccard"] for r in rows) / len(rows), 4),
            "min_jaccard": min(r["pool_jaccard"] for r in rows),
        },
        "gold_reachability": {
            "in_start_five_route": sum(1 for r in rows if r["gold_in_start_five"]),
            "in_start_four_route": sum(1 for r in rows if r["gold_in_start_four"]),
            "in_pool_five_route": sum(1 for r in rows if r["gold_in_pool_five"]),
            "in_pool_four_route": sum(1 for r in rows if r["gold_in_pool_four"]),
            "note": "the 42 are S1-missed, so gold is by construction not in the start set",
        },
        "detail": rows,
    }
    (OUT / "scope.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "detail"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
