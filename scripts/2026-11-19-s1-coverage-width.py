"""Rebuild the full 4+1 fused S1 ranking and measure per-task full-coverage width.

The frozen rows truncate `files` to 50 because KS max is 50, so the full ranking was
never persisted. This script recomputes the same fusion (four rule routes + the model
single-list route) and finds, per task, how many leading files are needed before every
gold target file - and every gold function's owning file - is inside the window.

Zero model calls: the fifth route is read from the frozen 045 singlelist replies.
Gold is used only for post-hoc coverage measurement.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage_full", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"


def width_for(ranking, targets):
    """Leading-file count needed to include every target, or None if some never appear.

    Returns (0, []) for a task with no targets: an empty set is trivially covered.
    """
    if not targets:
        return 0, []
    position = {path: i + 1 for i, path in enumerate(ranking)}
    missing = [t for t in targets if t not in position]
    if missing:
        return None, missing
    return max(position[t] for t in targets), []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES)
               if r.get("status") == "ok" and r.get("files")}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    iids = sorted(frozen.keys() & singles.keys() & snapshots.keys() & issues.keys())
    if args.limit:
        iids = iids[:args.limit]
    out = ROOT / "runs/s2-recovery/061-coverage-width" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "experiment": "061-coverage-width", "mode": "zero-call full-ranking coverage width",
        "tasks": len(iids), "model_calls": 0, "rss_limit_mb": 2400,
        "ranking": "4 rule routes (content, path, symbol, prf) + model single-list route, RRF k=60",
        "source_fifth_route": str(SINGLES.relative_to(ROOT)).replace("\\", "/"),
        "frozen_reference": str(FROZEN.relative_to(ROOT)).replace("\\", "/"),
        "gold_use": "coverage measurement only",
        "note": "frozen rows keep only top-50; full ranking rebuilt here"}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    started, peak = time.monotonic(), memguard.rss_mb()
    tie_tasks = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, iid in enumerate(iids, 1):
            if iid not in done:
                stats = coverage.file_statistics(connection, cache, snapshots[iid])
                four = coverage.four_routes(*stats, coverage.tokenize_text(issues[iid]["problem_statement"]))
                model = analysis.clean(singles[iid]["files"])
                ranking = analysis.rrf(four + [model])
                reference = frozen[iid]
                # The frozen row must equal this rebuild up to ordering of exact RRF ties.
                # RRF ties are common at the tail; they do not change set coverage, only order.
                prefix = reference["files"]
                tied = ranking[:len(prefix)] != prefix
                prefix_same_set = set(ranking[:len(prefix)]) == set(prefix)
                assert prefix_same_set, (iid, "frozen prefix differs as a set, not just by ties")
                if tied:
                    tie_tasks.append({"iid": iid,
                                      "positions": [i for i, (x, y) in enumerate(zip(ranking[:len(prefix)], prefix)) if x != y]})
                gold_files = [p for p in dict.fromkeys(reference["gold_files"])]
                gold_keys = reference["gold_keys"]
                gold_owner = list(dict.fromkeys(k[0] for k in gold_keys))
                w_files, miss_files = width_for(ranking, gold_files)
                w_funcs, miss_funcs = width_for(ranking, gold_owner)
                row = {"iid": iid, "ranking_total": len(ranking),
                       "gold_files": len(gold_files), "gold_functions": len(gold_keys),
                       "gold_owner_files": len(gold_owner),
                       "width_all_gold_files": w_files, "width_all_gold_function_files": w_funcs,
                       "unreachable_gold_files": miss_files, "unreachable_gold_function_files": miss_funcs,
                       "gold_file_positions": [ranking.index(p) + 1 if p in ranking else None for p in gold_files],
                       "top50_end": reference["files"][-1] if reference["files"] else None}
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                done[iid] = row
                peak = max(peak, memguard.rss_mb())
                del stats, four, model, ranking
                gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 25 == 0 or number == len(iids):
                print(f"{number}/{len(iids)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)

    records = [done[iid] for iid in iids]

    def summarise(key, misskey):
        values = sorted(r[key] for r in records if r[key] is not None)
        unreachable = [r["iid"] for r in records if r[key] is None]
        return {"tasks": len(records), "covered_all": len(values),
                "unreachable_tasks": len(unreachable), "unreachable_iids": unreachable,
                "min": values[0] if values else None,
                "p25": values[int(0.25 * (len(values) - 1))] if values else None,
                "median": statistics.median(values) if values else None,
                "p75": values[int(0.75 * (len(values) - 1))] if values else None,
                "p90": values[int(0.90 * (len(values) - 1))] if values else None,
                "p99": values[int(0.99 * (len(values) - 1))] if values else None,
                "max": values[-1] if values else None,
                "mean": round(statistics.mean(values), 1) if values else None,
                "histogram": {str(k): sum(1 for v in values if v <= k) for k in (10, 20, 30, 50, 64, 100, 150, 200, 300, 500, 1000)}}

    summary = {"tasks": len(records),
               "all_gold_files": summarise("width_all_gold_files", "unreachable_gold_files"),
               "all_gold_function_files": summarise("width_all_gold_function_files", "unreachable_gold_function_files"),
               "ranking_total": {"median": statistics.median([r["ranking_total"] for r in records]),
                                 "min": min(r["ranking_total"] for r in records),
                                 "max": max(r["ranking_total"] for r in records)},
               "single_gold_file_tasks": sum(1 for r in records if r["gold_files"] == 1),
               "multi_gold_file_tasks": sum(1 for r in records if r["gold_files"] > 1),
               "max_gold_files": max(r["gold_files"] for r in records),
               "frozen_prefix_tie_tasks": len(tie_tasks),
               "frozen_prefix_tie_details": tie_tasks,
               "elapsed_s": round(time.monotonic() - started, 1),
               "peak_rss_mb": round(peak, 1)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()