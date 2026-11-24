"""What does the independent population actually cost, and how big is it?

The plan wants one paid call per task. Building the frozen S1 requires the model's single list
(R5), which run 045 paid 4,059,781 prompt tokens for over 300 tasks. That is a real per-task
cost the plan did not include, so this measures it against the alternative.

For a bounded prefix of the independent pool:
  - derive gold from the fix patch, keep tasks with exactly one gold file (matches the 42)
  - compute the four-route S1 (zero calls)
  - report how many tasks land in the stage's population, i.e. gold outside top 10
  - report the seed-set overlap that the R5 route would perturb, using the 42-task measurement

Costs are reported as prompt tokens using the measured 045 per-task average, not guessed.
"""
from __future__ import annotations

import argparse
import gc
import json
import re
import sqlite3
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util

import memguard
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "cov107", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

OUT = ROOT / "runs/s2-recovery/107-independent-population/20261123-estimate"
TEST = ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl"
# own cache: never write into an archived run's cache, that corpus is frozen
STATS = OUT / "stats-cache.sqlite3"
FILE_RE = re.compile(r"^\+\+\+ b/(.+)$", re.M)

R5_PROMPT_PER_TASK = 4059781 / 300      # measured in 045
PICK_PROMPT_PER_TASK = 1450             # measured in 100, path arm


def gold_from_patch(patch):
    files = []
    for m in FILE_RE.finditer(patch or ""):
        p = m.group(1).strip()
        name = Path(p).name
        if not p.endswith(".py"):
            continue
        if "/tests/" in p or p.startswith("tests/") or name.startswith("test_") \
                or name == "conftest.py":
            continue
        if p not in files:
            files.append(p)
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=120)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    mapping = json.loads((ROOT / "runs/s2-recovery/105-independent-pool/20261123-pool/mapping.json")
                         .read_text(encoding="utf-8"))
    ind = set(mapping["test_independent_ids"])
    test = [json.loads(l) for l in open(TEST, encoding="utf-8")]
    by_id = {r["instance_id"]: r for r in test if r["instance_id"] in ind}
    issues = {r["instance_id"]: r for r in coverage.read_rows(PATHS.issues_jsonl)}

    candidates = []
    for iid in sorted(ind):
        g = gold_from_patch(by_id[iid].get("patch"))
        if len(g) == 1 and iid in issues:
            candidates.append((iid, g[0]))
    print(f"exactly-one-gold independent tasks: {len(candidates)}", flush=True)

    sample = candidates[:a.limit]
    rows_path = OUT / "rows.jsonl"
    done = set()
    if rows_path.exists():
        done = {json.loads(l)["iid"] for l in open(rows_path, encoding="utf-8")}

    started = time.monotonic()
    with sqlite3.connect(PATHS.db, uri=True) as db, sqlite3.connect(STATS) as cache:
        snaps = {(repo, commit): sid for sid, repo, commit in db.execute(
            "SELECT snapshot_id, repo, base_commit FROM snapshots")}
        for n, (iid, gold) in enumerate(sample, 1):
            if iid in done:
                continue
            issue = issues[iid]
            snap = snaps[(issue["repo"], issue["base_commit"])]
            stats = coverage.file_statistics(db, cache, snap)
            terms = coverage.tokenize_text(issue["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four)
            rank = next((i + 1 for i, p in enumerate(ranking) if p == gold), None)
            record = {
                "iid": iid, "gold": gold, "files_ranked": len(ranking),
                "gold_rank_four_route": rank,
                "in_population": rank is None or rank > 10,
                "in_candidates_11_60": bool(rank and 11 <= rank <= 60),
            }
            with rows_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            del stats, four, ranking
            gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 20 == 0 or n == len(sample):
                el = time.monotonic() - started
                print(f"  {n}/{len(sample)} {iid} rank={rank} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={el:.0f}s", flush=True)

    rows = [json.loads(l) for l in open(rows_path, encoding="utf-8")]
    pop = [r for r in rows if r["in_population"]]
    summary = {
        "profiled": len(rows),
        "in_population": len(pop),
        "population_rate": round(len(pop) / max(1, len(rows)), 4),
        "in_candidates_11_60": sum(1 for r in rows if r["in_candidates_11_60"]),
        "projected_population_size": int(len(candidates) * len(pop) / max(1, len(rows))),
        "cost_per_task_two_calls_prompt_tokens": round(R5_PROMPT_PER_TASK + PICK_PROMPT_PER_TASK),
        "cost_per_task_one_call_prompt_tokens": PICK_PROMPT_PER_TASK,
        "r5_note": "frozen S1 needs the model single list; 045 paid 4,059,781 prompt tokens "
                   "for 300 tasks",
        "detail": rows,
    }
    (OUT / "estimate.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "detail"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
