"""064 zero-call: does cross-origin agreement identify the missed target?

"Cross-location" reading 1: a signal votes for a pool file; several signals agreeing.
  Already measured in 063 - at top5, 29/42 tasks have the gold in zero arms' top5.
"Cross-location" reading 2 (this script): each of the 10 read seeds independently
  reaches some pool files. A file reached from MANY distinct seeds is a stronger
  candidate than one reached once. This is a real intersection signal over origins,
  not over ranking heuristics.

We measure, for each pool file, how many distinct seeds reach it within 1 hop and
within 2 hops, then check whether the gold target ranks near the top of that count.

Zero model calls. Gold used only for post-hoc measurement.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage064", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
POOL = 290
ARMS = ("origin_count_1hop", "origin_count_2hop", "origin_frac", "union_combo", "pool_order")
KS = (5, 10, 20, 50)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--pool", type=int, default=POOL)
    args = parser.parse_args()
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
    out = ROOT / "runs/s2-recovery/064-cross-origin" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "experiment": "064-cross-origin", "mode": "zero-call cross-origin agreement",
        "tasks": len(iids), "model_calls": 0, "rss_limit_mb": 2400,
        "pool": f"4+1 fused ranking ranks 11-{10 + args.pool}",
        "signal": "number of distinct seeds (of the 10 read files) reaching each pool file",
        "arms": list(ARMS), "budget": "5 extra reads",
        "gold_use": "post-hoc ranking measurement only"},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    started, peak = time.monotonic(), memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, iid in enumerate(iids, 1):
            if iid in done:
                continue
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = analysis.rrf(four + [analysis.clean(singles[iid]["files"])])
            seeds_all = list(frozen[iid]["files"][:10])
            pool = list(ranking[len(seeds_all):len(seeds_all) + args.pool])
            gold = list(dict.fromkeys(frozen[iid]["gold_files"]))
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                seeds = [p for p in seeds_all if p in allowed]
                count1, count2 = Counter(), Counter()
                for s in seeds:
                    # 1 hop from this seed
                    one = {p for p in (repo.file_imports[s] & allowed) if p != s}
                    for p in one:
                        count1[p] += 1
                        count2[p] += 1
                    # 2 hops from this seed, excluding the seed itself
                    for p in one:
                        for q in (repo.file_imports[p] & allowed):
                            if q != s and q not in one:
                                count2[q] += 1
                seed_set = set(seeds)
                pool_set = [p for p in pool if p not in seed_set]
                n = max(1, len(seeds))
                def ordered(key):
                    return sorted(pool_set, key=lambda p: (key(p), pool_set.index(p)))
                orderings = {
                    "origin_count_1hop": ordered(lambda p: -count1[p]),
                    "origin_count_2hop": ordered(lambda p: -count2[p]),
                    "origin_frac": ordered(lambda p: -(round(count1[p] / n, 6))),
                    "union_combo": ordered(lambda p: (-count1[p], -count2[p])),
                    "pool_order": list(pool_set),
                }
                arms = {}
                for arm, seq in orderings.items():
                    pos = {p: i + 1 for i, p in enumerate(seq)}
                    arms[arm] = {"gold_ranks": {g: pos.get(g) for g in gold},
                                 "hit_at": {str(k): sum(1 for g in gold if pos.get(g) and pos[g] <= k)
                                            for k in KS}}
                gs = gold[0] if gold else None
                row = {"iid": iid, "pool_size": len(pool_set), "seeds": len(seeds),
                       "gold_files": gold,
                       "gold_origin_count_1hop": count1.get(gs, 0) if gs else None,
                       "gold_origin_count_2hop": count2.get(gs, 0) if gs else None,
                       "max_origin_count_1hop": max((count1[p] for p in pool_set), default=0),
                       "max_origin_count_2hop": max((count2[p] for p in pool_set), default=0),
                       "pool_files_with_count1_gt0": sum(1 for p in pool_set if count1[p] > 0),
                       "pool_files_with_count2_gt0": sum(1 for p in pool_set if count2[p] > 0),
                       "arms": arms}
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            done[iid] = row
            del stats, four, ranking
            gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 25 == 0 or number == len(iids):
                print(f"{number}/{len(iids)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)

    records = [done[iid] for iid in iids]
    missed = [r for r in records if set(r["gold_files"]) - set(frozen[r["iid"]]["files"][:10])]
    summary = {"tasks": len(records), "tasks_missed_by_s1": len(missed),
               "cohort_missed": {}, "cohort_all": {},
               "origin_counts_missed": {},
               "elapsed_s": round(time.monotonic() - started, 1),
               "peak_rss_mb": round(peak, 1)}
    for name, cohort in (("cohort_missed", missed), ("cohort_all", records)):
        for arm in ARMS:
            summary[name][arm] = {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in cohort) for k in KS}
            ranks = [v for r in cohort for v in r["arms"][arm]["gold_ranks"].values() if v]
            summary[name][arm]["gold_rank_median"] = statistics.median(ranks) if ranks else None
    for key in ("gold_origin_count_1hop", "gold_origin_count_2hop",
                "max_origin_count_1hop", "pool_files_with_count1_gt0", "pool_files_with_count2_gt0"):
        v = sorted(r[key] for r in missed if r[key] is not None)
        summary["origin_counts_missed"][key] = {
            "median": statistics.median(v) if v else None, "mean": round(statistics.mean(v), 1) if v else None,
            "min": v[0] if v else None, "max": v[-1] if v else None,
            "zero": sum(1 for x in v if x == 0), "tasks": len(v)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()