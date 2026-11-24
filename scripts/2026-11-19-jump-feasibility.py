"""062 zero-call: from the S1 top-10 files, how far is the missed target, and how wide
is the jump set the selector would have to choose from?

For every task we take the frozen S1 top-10 seeds and measure, on the import graph:
  - graph distance from the seeds to the gold target file
  - size of the 1-hop and 2-hop jump sets (test files and seeds excluded)
  - how many of those jump candidates are "issue-relevant" by the R2 path route
Then we estimate the prompt cost of showing the remaining candidates as compact cards.

Gold is used only for post-hoc measurement. No model calls.
"""
from __future__ import annotations

import argparse
from collections import deque
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage062", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
FULL = ROOT / "runs/s2-recovery/061-coverage-width/20261119-full299/rows.jsonl"


def hops(seeds, adjacent, limit=4):
    found = dict.fromkeys(seeds, 0)
    pending = deque(seeds)
    while pending:
        path = pending.popleft()
        if found[path] >= limit:
            continue
        for other in adjacent(path):
            if other not in found:
                found[other] = found[path] + 1
                pending.append(other)
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    full = {r["iid"]: r for r in coverage.read_rows(FULL)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    iids = sorted(frozen.keys() & full.keys() & snapshots.keys() & issues.keys())
    if args.limit:
        iids = iids[:args.limit]
    out = ROOT / "runs/s2-recovery/062-jump-feasibility" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "experiment": "062-jump-feasibility", "mode": "zero-call jump reachability",
        "tasks": len(iids), "model_calls": 0, "rss_limit_mb": 2400,
        "seeds": "frozen S1 top-10 files",
        "graph": "Repository.file_imports, both directions, test files and seeds excluded from candidates",
        "jump_set": "files at exactly 1 hop and within 2 hops from the seeds",
        "gold_use": "post-hoc distance and coverage measurement only"},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    started, peak = time.monotonic(), memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for number, iid in enumerate(iids, 1):
            if iid not in done:
                seeds = list(frozen[iid]["files"][:10])
                gold = list(dict.fromkeys(frozen[iid]["gold_files"]))
                inside = [g for g in gold if g in seeds]
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    seed_set = set(seeds) & allowed
                    adjacent = lambda p: sorted(repo.file_imports[p] & allowed)
                    distances = hops(seed_set, adjacent)
                    one = {p for p, d in distances.items() if d == 1 and p not in seed_set}
                    two = {p for p, d in distances.items() if d == 2 and p not in seed_set}
                    gold_dist = {g: distances.get(g) for g in gold}
                    row = {"iid": iid, "seeds": len(seeds), "seeds_in_corpus": len(seed_set),
                           "gold_files": gold, "gold_in_top10": inside,
                           "gold_missed": [g for g in gold if g not in seed_set],
                           "gold_distance": gold_dist,
                           "jump1_size": len(one), "jump2_size": len(one | two),
                           "connected_files": len(distances),
                           "corpus_files": len(allowed),
                           "remaining_after_top10": max(0, len(allowed) - len(seed_set)),
                           "gold_in_jump1": [g for g in gold if distances.get(g) == 1],
                           "gold_in_jump2": [g for g in gold if distances.get(g) == 2]}
                    peak = max(peak, memguard.rss_mb())
                finally:
                    del repo
                    gc.collect()
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                done[iid] = row
            memguard.check(2400, iid)
            if number == 1 or number % 25 == 0 or number == len(iids):
                print(f"{number}/{len(iids)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)

    records = [done[iid] for iid in iids]
    missed = [r for r in records if r["gold_missed"]]
    def dist_counts(rows):
        buckets = {"1": 0, "2": 0, "3+": 0, "unreachable": 0}
        for r in rows:
            for g in r["gold_missed"]:
                d = r["gold_distance"].get(g)
                if d is None:
                    buckets["unreachable"] += 1
                elif d == 1:
                    buckets["1"] += 1
                elif d == 2:
                    buckets["2"] += 1
                else:
                    buckets["3+"] += 1
        return buckets
    def sizes(key, rows):
        v = sorted(r[key] for r in rows)
        if not v:
            return {"median": None, "mean": None, "p90": None, "max": None, "min": None, "tasks": 0}
        return {"median": statistics.median(v), "mean": round(statistics.mean(v), 1),
                "p90": v[int(0.90 * (len(v) - 1))], "max": v[-1], "min": v[0], "tasks": len(v)}
    summary = {
        "tasks": len(records),
        "tasks_with_missed_gold": len(missed),
        "missed_targets": sum(len(r["gold_missed"]) for r in records),
        "missed_target_distance": dist_counts(missed),
        "all_target_distance": dist_counts(records),
        "jump1_size_all": sizes("jump1_size", records),
        "jump2_size_all": sizes("jump2_size", records),
        "jump1_size_missed": sizes("jump1_size", missed),
        "jump2_size_missed": sizes("jump2_size", missed),
        "corpus_files": sizes("corpus_files", records),
        "remaining_after_top10": sizes("remaining_after_top10", records),
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1)}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()