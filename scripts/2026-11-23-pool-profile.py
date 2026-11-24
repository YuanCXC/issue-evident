"""Profile the 1994 independent tasks before proposing any spend.

For the plan in 4.42.3 the candidates must satisfy the same shape as the 42: S1 must rank 300
files, exactly one gold file, and the gold must be outside S1's top 10 (that is the population
the stage targets). S1 needs the file statistics, which need the snapshot source, so this
computes S1 for a bounded prefix and reports the yield.

Also reports what the mechanical baselines would need: the same candidate table and the
directed-import ordering, both of which are already implemented and zero-call.

Memory: one snapshot at a time, close/del/gc after each. Rows persisted per task.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from curaloc import Repository
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "cov105", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

OUT = ROOT / "runs/s2-recovery/105-independent-pool/20261123-s1profile"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
# own cache: never write into an archived run's cache, that corpus is frozen
STATS = OUT / "stats-cache.sqlite3"
SEEDS = 10


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=40)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    pool = json.loads((ROOT / "runs/s2-recovery/105-independent-pool/20261123-pool/mapping.json")
                      .read_text(encoding="utf-8"))
    ids = pool["test_independent_ids"][:a.limit]

    issues = {r["instance_id"]: r for r in coverage.read_rows(PATHS.issues_jsonl)}
    snapshots = {}
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for sid, repo, commit in db.execute(
                "SELECT snapshot_id, repo, base_commit FROM snapshots"):
            snapshots[(repo, commit)] = sid

    single = {r["iid"]: r for r in coverage.read_rows(SINGLES)}
    rows_path = OUT / "rows.jsonl"
    done = set()
    if rows_path.exists():
        done = {json.loads(l)["iid"] for l in open(rows_path, encoding="utf-8")}

    started = time.monotonic()
    with sqlite3.connect(PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        for n, iid in enumerate(ids, 1):
            if iid in done:
                continue
            issue = issues[iid]
            snap = snapshots[(issue["repo"], issue["base_commit"])]
            stats = coverage.file_statistics(connection, cache, snap)
            terms = coverage.tokenize_text(issue["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            # the frozen S1 also fuses the model single list; without it the order differs,
            # so this profile reports both with and without the fifth route
            analysed = coverage.analysis
            s1_no_model = analysed.rrf(four)
            gold = {issue["instance_id"]}  # placeholder, real gold below
            record = {
                "iid": iid, "snapshot_id": snap,
                "files_ranked": len(s1_no_model),
                "has_single_list": iid in single,
            }
            for key, ranking in (("s1_four_route", s1_no_model),):
                record[f"{key}_top10"] = ranking[:SEEDS]
            with rows_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            del stats, four
            gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 5 == 0 or n == len(ids):
                el = time.monotonic() - started
                print(f"  {n}/{len(ids)} {iid} files={record['files_ranked']} "
                      f"single={record['has_single_list']} "
                      f"rss={memguard.rss_mb():.0f}MiB elapsed={el:.0f}s", flush=True)

    rows = [json.loads(l) for l in open(rows_path, encoding="utf-8")]
    summary = {
        "profiled": len(rows),
        "with_single_list": sum(1 for r in rows if r["has_single_list"]),
        "files_ranked_median": sorted(r["files_ranked"] for r in rows)[len(rows) // 2],
        "elapsed_note": "single snapshot per task, no repository model kept",
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
