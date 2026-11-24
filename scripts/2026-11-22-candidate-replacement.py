"""097 zero-call pre-check: build the A / B / C candidate lists and audit the replacement.

Plan section 4.34. Three arms share a fixed 50-slot candidate table and the same 074-A
paths prompt; only the tail of the table differs.

  A  the frozen 074 candidate list, S1 ranks 11-60, order preserved
  B  directed import: from the 096 forward-import pool, drop the 10 seeds and anything
     already in A, order what remains by the frozen full S1 order, take at most 10, and
     use them to replace the same number of A tail entries
  C  equal-count continuation: replace the same number of entries, but fill the new
     slots from the frozen S1 order starting at rank 61

B and C always share A's first 40 entries. Neither may introduce a test path or a
`__init__.py`.

This pre-check answers, per task and in total, what 4.34 asks for before any model call:

  target newly admitted by B   (the target was outside A's 50 and is inside B's)
  target lost by replacement   (the target was inside A's 50 and was displaced)
  target in pool but outside   (it is in the 50 and therefore not a candidate failure)

The continuation condition is pre-declared: B must admit at least one target that A did not
carry, and the arm-wide coverage must not fall below A's. Replacement counts are NOT
adjusted after seeing this - 10 is the frozen trial value.

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.util
import json
from collections import defaultdict
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov097", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind097", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

RUN074 = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/097-candidate-replacement/20261122-precheck42"
MAX_NEW = 10
FIXED_PREFIX = 40
SLOTS = 50


def forward_pool(repo, allowed, seed_set):
    """The 096 directed forward-import pool: candidate -> {imported local names}."""
    modules = binding.module_index(repo.source)
    names = defaultdict(set)
    for p in seed_set:
        if p.endswith("/__init__.py"):
            continue
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
        except SyntaxError:
            continue
        for local, dotted in table.items():
            for q in binding.resolve_module(dotted, modules):
                if q == p or q in seed_set or q not in allowed or q.endswith("/__init__.py"):
                    continue
                names[q].add(local.rsplit(".", 1)[-1])
    return names


def eligible(path):
    return path.endswith(".py") and not path.endswith("/__init__.py")


def build_arm(a_paths, order_rank, new_paths, replace_count):
    """Replace the last `replace_count` entries of A with `new_paths`, prefix fixed."""
    keep = a_paths[:SLOTS - replace_count]
    return keep + new_paths[:replace_count]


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
    log = (OUT / "rows.jsonl").open("w", encoding="utf-8")
    rows = []
    try:
        with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
            for n, iid in enumerate(missed, 1):
                seeds = frozen[iid]["files"][:10]
                seed_set = set(seeds)
                record = json.loads((RUN074 / "inputs" / f"{iid}.json").read_text(encoding="utf-8"))
                a_paths = [c["path"] for c in record["candidates"]]
                s1_order = record["full_order"]
                s1_rank = {p: i + 1 for i, p in enumerate(s1_order)}
                target = record["gold_targets"][0]
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                    pool = forward_pool(repo, allowed, seed_set)

                    # B's new candidates: import pool, not already read, not already in A
                    outside = [p for p in pool if p not in set(a_paths) and eligible(p)]
                    outside.sort(key=lambda p: (s1_rank.get(p, 10 ** 9), p))
                    b_new = outside[:MAX_NEW]
                    replace_count = min(len(b_new), MAX_NEW)

                    # C's new candidates: the same count, from rank 61 onward in S1
                    a_set = set(a_paths)
                    c_cand = [p for p in s1_order
                              if s1_rank[p] > 60 and p not in a_set and eligible(p)]
                    c_cand.sort(key=lambda p: s1_rank[p])
                    c_new = c_cand[:replace_count]

                    b_paths = build_arm(a_paths, s1_rank, b_new, replace_count)
                    c_paths = build_arm(a_paths, s1_rank, c_new, replace_count)

                    # displaced entries are the A tail that lost its slot
                    displaced = a_paths[SLOTS - replace_count:] if replace_count else []
                    row = {
                        "iid": iid, "target": target, "replace_count": replace_count,
                        "pool_size": len(pool),
                        "b_available": len(outside), "c_available": len(c_cand),
                        "a_has_target": target in a_paths,
                        "b_has_target": target in b_paths,
                        "c_has_target": target in c_paths,
                        "b_new": b_new, "c_new": c_new, "displaced": displaced,
                        "target_in_import_pool": target in pool,
                        "target_s1_rank": s1_rank.get(target),
                        "b_new_ranks": [s1_rank.get(p) for p in b_new],
                        "prefix_shared_ok": (b_paths[:SLOTS - replace_count]
                                             == a_paths[:SLOTS - replace_count]
                                             == c_paths[:SLOTS - replace_count]),
                        "no_dup_b": len(set(b_paths)) == len(b_paths),
                        "no_dup_c": len(set(c_paths)) == len(c_paths),
                        "size_b": len(b_paths), "size_c": len(c_paths),
                    }
                    # did the target newly enter, or fall out?
                    row["target_new_in_b"] = (not row["a_has_target"]) and row["b_has_target"]
                    row["target_lost_in_b"] = row["a_has_target"] and not row["b_has_target"]
                    row["target_new_in_c"] = (not row["a_has_target"]) and row["c_has_target"]
                    row["target_lost_in_c"] = row["a_has_target"] and not row["c_has_target"]
                    rows.append(row)
                    log.write(json.dumps(row, ensure_ascii=False) + "\n")
                    log.flush()
                    memguard.check(2400, iid)
                finally:
                    del repo
                    gc.collect()
                if n == 1 or n % 7 == 0 or n == len(missed):
                    r = rows[-1]
                    print(f"{n}/{len(missed)} {iid} repl={r['replace_count']} "
                          f"pool={r['pool_size']} b_avail={r['b_available']} "
                          f"A={r['a_has_target']} B={r['b_has_target']} C={r['c_has_target']} "
                          f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        log.close()

    summary = {
        "tasks": len(rows),
        "coverage": {
            "A": sum(1 for r in rows if r["a_has_target"]),
            "B": sum(1 for r in rows if r["b_has_target"]),
            "C": sum(1 for r in rows if r["c_has_target"]),
        },
        "movement": {
            "target_new_in_b": sum(1 for r in rows if r["target_new_in_b"]),
            "target_lost_in_b": sum(1 for r in rows if r["target_lost_in_b"]),
            "target_new_in_c": sum(1 for r in rows if r["target_new_in_c"]),
            "target_lost_in_c": sum(1 for r in rows if r["target_lost_in_c"]),
        },
        "replace_count": {
            "median": statistics.median([r["replace_count"] for r in rows]),
            "min": min(r["replace_count"] for r in rows),
            "max": max(r["replace_count"] for r in rows),
            "tasks_full_10": sum(1 for r in rows if r["replace_count"] == 10),
            "tasks_zero": sum(1 for r in rows if r["replace_count"] == 0),
        },
        "import_pool": {
            "target_in_pool": sum(1 for r in rows if r["target_in_import_pool"]),
            "pool_size_median": statistics.median([r["pool_size"] for r in rows]),
        },
        "checks": {
            "prefix_shared_all": all(r["prefix_shared_ok"] for r in rows),
            "no_duplicates_all": all(r["no_dup_b"] and r["no_dup_c"] for r in rows),
            "all_size_50": all(r["size_b"] == 50 and r["size_c"] == 50 for r in rows),
        },
        "new_in_b_iids": [r["iid"] for r in rows if r["target_new_in_b"]],
        "lost_in_b_iids": [r["iid"] for r in rows if r["target_lost_in_b"]],
        "details": rows,
    }
    gate_pass = (summary["movement"]["target_new_in_b"] >= 1
                 and summary["coverage"]["B"] >= summary["coverage"]["A"]
                 and summary["checks"]["prefix_shared_all"]
                 and summary["checks"]["no_duplicates_all"]
                 and summary["checks"]["all_size_50"])
    summary["precheck_pass"] = gate_pass
    summary["gate_rule"] = ("B admits >=1 target A lacked AND B coverage >= A coverage "
                            "AND prefix/dup/size checks all hold")
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
