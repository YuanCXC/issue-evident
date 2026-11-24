"""How much of the frozen S1 can be rebuilt on independent tasks?

The frozen S1 is a 5-way RRF: four mechanical routes plus the model's single list (R5), and R5
comes from run 045's `20261118-singlelist300`, which exists only for the 300 Lite tasks. On an
independent task the model list is missing.

Two ways to proceed, and this measures the difference rather than choosing:
  A  four-route-only S1 (no model list). Zero extra calls, but it is NOT the frozen S1.
  B  pay one model call per task to build R5, then the frozen S1 is reproduced exactly.

This script measures A vs the frozen S1 on the 42 design tasks, where both exist, so the size
of the substitution error is known before any spend. It also derives gold files for the
independent pool from the fix patches.
"""
from __future__ import annotations

import gc
import json
import re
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
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "cov106", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

OUT = ROOT / "runs/s2-recovery/106-independent-shape/20261123-s1gap"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
# own cache: never write into an archived run's cache, that corpus is frozen
STATS = OUT / "stats-cache.sqlite3"


FILE_RE = re.compile(r"^\+\+\+ b/(.+)$", re.M)


def gold_from_patch(patch):
    """Gold = files touched by the fix patch, excluding tests."""
    files = []
    for m in FILE_RE.finditer(patch or ""):
        p = m.group(1).strip()
        if p.endswith(".py") and not p.startswith("tests/") and "/tests/" not in p \
                and not Path(p).name.startswith("test_") and Path(p).name != "conftest.py":
            if p not in files:
                files.append(p)
    return files


def main():
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    single = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"]
                 for r in coverage.read_rows(PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(PATHS.issues_jsonl)}
    iids = sorted(frozen)

    gaps = []
    with sqlite3.connect(PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        for n, iid in enumerate(iids, 1):
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            four_only = coverage.analysis.rrf(four)
            with_model = coverage.analysis.rrf(
                four + [coverage.analysis.clean(single[iid]["files"])])
            gold = set(frozen[iid]["gold_files"])
            seeds4 = set(four_only[:10])
            seeds5 = set(with_model[:10])
            gaps.append({
                "iid": iid,
                "four_only_hits_top10": bool(gold & seeds4),
                "frozen_hits_top10": bool(gold & seeds5),
                "seed_sets_equal": seeds4 == seeds5,
                "overlap": len(seeds4 & seeds5),
                "gold_rank_four": next((i + 1 for i, p in enumerate(four_only) if p in gold), None),
                "gold_rank_frozen": next((i + 1 for i, p in enumerate(with_model) if p in gold), None),
            })
            del stats, four, four_only, with_model
            gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 10 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} rss={memguard.rss_mb():.0f}MiB", flush=True)

    agree = sum(1 for g in gaps if g["four_only_hits_top10"] == g["frozen_hits_top10"])
    summary = {
        "tasks": len(gaps),
        "top10_membership_agrees": agree,
        "frozen_hits": sum(1 for g in gaps if g["frozen_hits_top10"]),
        "four_only_hits": sum(1 for g in gaps if g["four_only_hits_top10"]),
        "seed_sets_identical": sum(1 for g in gaps if g["seed_sets_equal"]),
        "mean_top10_overlap": round(sum(g["overlap"] for g in gaps) / len(gaps), 2),
        "detail": gaps,
    }
    (OUT / "s1gap.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "detail"},
                     ensure_ascii=False, indent=2))

    # gold derivation on the independent pool
    test = [json.loads(l) for l in open(ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl",
                                       encoding="utf-8")]
    mapping = json.loads((ROOT / "runs/s2-recovery/105-independent-pool/20261123-pool/mapping.json")
                         .read_text(encoding="utf-8"))
    ind = set(mapping["test_independent_ids"])
    gold_counts = []
    for r in test:
        if r["instance_id"] in ind:
            g = gold_from_patch(r.get("patch"))
            gold_counts.append(len(g))
    (OUT / "gold.json").write_text(json.dumps({
        "independent_tasks": len(gold_counts),
        "with_exactly_one_gold": sum(1 for c in gold_counts if c == 1),
        "with_zero_gold": sum(1 for c in gold_counts if c == 0),
        "with_many_gold": sum(1 for c in gold_counts if c > 1),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print()
    print("independent pool gold shape:", {
        "tasks": len(gold_counts),
        "one": sum(1 for c in gold_counts if c == 1),
        "zero": sum(1 for c in gold_counts if c == 0),
        "many": sum(1 for c in gold_counts if c > 1)})


if __name__ == "__main__":
    main()
