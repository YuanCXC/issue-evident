"""084 zero-call: how much issue-side signal is left after S1, and can an intersection help?

The premise under test: S1's four routes already extract essentially all the issue-to-code
similarity available, so any further arm built on matching issue words against code cannot
add information - it can only re-rank inside a band where that signal has already been
spent. If true, 083's failure is not an implementation accident but the predicted outcome,
and the 079/081 "issue x call edge" family is a dead end by construction.

Measured from frozen artifacts only:

  P1 the issue-similarity distribution inside the pool: is the target distinguishable
     from other pool files on the very signal S1 already used?
  P2 the spread of S1's own score between the target and its pool neighbours. A wide gap
     means S1 left ordering information; a flat distribution means it is exhausted.
  P3 the ceiling of an "issue AND structure" intersection: even with a perfect rule, how
     many tasks have a target that any issue-word rule could single out at all?

No model calls.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov084", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
STATS = ROOT / "runs/s2-recovery/080-centrality-baseline/20261121-seeds42/stats-cache.sqlite3"
OUT = ROOT / "runs/s2-recovery/084-issue-exhaustion/20261121-band42"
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
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    import sqlite3
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)][0]
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            # route 1 = full-text BM25: recover the raw scores, since four_routes returns
            # only orderings. Same BM25 the S1 route uses, so the scale is S1's own.
            paths, counters, lengths, names = stats
            bm25 = coverage.BM25(counters, lengths)
            raw = bm25.score_query(terms)
            score_of = {p: raw[i] for i, p in enumerate(paths)}
            routes = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(routes + [coverage.analysis.clean(singles[iid]["files"])])
            pool = ranking[POOL_FROM - 1:POOL_TO]
            scores = [score_of.get(p, 0.0) for p in pool]
            tscore = score_of.get(target, 0.0)
            if not scores:
                continue
            finite = [s for s in scores if isinstance(s, (int, float)) and math.isfinite(s)]
            med = statistics.median(finite) if finite else 0.0
            above = sum(1 for s in finite if s > tscore)
            rows.append({
                "iid": iid, "target": target,
                "s1_rank": {p: i + 1 for i, p in enumerate(ranking)}.get(target),
                "pool_size": len(pool),
                "target_fulltext": tscore,
                "pool_fulltext_median": med,
                "pool_fulltext_max": max(finite) if finite else 0.0,
                "pool_files_scoring_above_target": above,
                "target_score_percentile": round(100 * (1 - above / max(1, len(finite))), 1),
                # how far the issue signal reaches: does the target beat the pool at all?
                "target_beats_pool_median": tscore > med,
            })
            if n == 1 or n % 10 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} s1rank={rows[-1]['s1_rank']} "
                      f"tgt_bm25={tscore:.2f} pool_max={rows[-1]['pool_fulltext_max']:.2f} "
                      f"above={above}", flush=True)

    pct = [r["target_score_percentile"] for r in rows]
    above_counts = [r["pool_files_scoring_above_target"] for r in rows]
    summary = {
        "tasks": len(rows),
        "P1_target_distinguishability_in_pool": {
            "target_beats_pool_median": sum(1 for r in rows if r["target_beats_pool_median"]),
            "median_percentile": statistics.median(pct),
            "median_files_scoring_above_target": statistics.median(above_counts),
            "tasks_where_target_is_top_scorer": sum(1 for r in rows if r["pool_files_scoring_above_target"] == 0),
            "tasks_where_100plus_beat_target": sum(1 for r in rows if r["pool_files_scoring_above_target"] >= 100),
        },
        "P2_s1_rank_check": {
            "median_s1_rank": statistics.median([r["s1_rank"] for r in rows if r["s1_rank"]]),
            "in_pool": sum(1 for r in rows if r["s1_rank"] and POOL_FROM <= r["s1_rank"] <= POOL_TO),
        },
        "P3_intersection_ceiling": {
            "note": "an issue-word rule can only single out a target that scores above every "
                    "other pool file; that is the count below",
            "max_tasks_any_issue_rule_could_separate": sum(
                1 for r in rows if r["pool_files_scoring_above_target"] == 0),
        },
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
