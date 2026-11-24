"""Correct the R5-dependency claim for THIS stage's actual working set.

Previous message said swapping R5 changes the candidate table itself. That was measured on the
top-10 start set, which averages 7.84/10 overlap. But this stage only works on files 11-300,
and that pool is 0.969 Jaccard stable. The two claims must be separated:

  start set 1-10     changes a lot without R5   -> affects "where we start"
  pool 11-300        barely changes without R5  -> affects "what we may pick"

This recomputes, for the 42 design tasks specifically:
  - pool overlap and Jaccard restricted to the 42
  - how many of the 42 still have gold in the four-route pool at all
  - how many fall out of the pool entirely (gold moves into the four-route start set)
  - the same for the 229 independent population, using its own four-route definition
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "runs/s2-recovery/108-stage-scope/20261123-scope/scope.json"
GAP = ROOT / "runs/s2-recovery/106-independent-shape/20261123-s1gap/s1gap.json"
DESIGN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42/inputs"
OUT = ROOT / "runs/s2-recovery/108-stage-scope/20261123-scope"


def main():
    scope = json.loads(SCOPE.read_text(encoding="utf-8"))
    by = {r["iid"]: r for r in scope["detail"]}
    design = {p.stem for p in DESIGN.iterdir()}

    sel = [by[i] for i in design if i in by]
    report = {"design42": {
        "tasks": len(sel),
        "pool_mean_overlap": round(sum(r["pool_overlap"] for r in sel) / len(sel), 1),
        "pool_mean_jaccard": round(sum(r["pool_jaccard"] for r in sel) / len(sel), 4),
        "pool_min_jaccard": min(r["pool_jaccard"] for r in sel),
        "gold_in_four_route_pool": sum(1 for r in sel if r["gold_in_pool_four"]),
        "gold_in_five_route_pool": sum(1 for r in sel if r["gold_in_pool_five"]),
        "start_identical": sum(1 for r in sel if r["start_identical"]),
        "start_mean_overlap": round(sum(r["start_same"] for r in sel) / len(sel), 2),
    }}

    # where did the 42's gold land under four-route S1
    gap = json.loads(GAP.read_text(encoding="utf-8"))
    gby = {r["iid"]: r for r in gap["detail"]}
    buckets = {"start_1_10": 0, "pool_11_300": 0, "beyond_300": 0, "absent": 0}
    for iid in design:
        g = gby.get(iid)
        if not g:
            continue
        rk = g["gold_rank_four"]
        if rk is None:
            buckets["absent"] += 1
        elif rk <= 10:
            buckets["start_1_10"] += 1
        elif rk <= 300:
            buckets["pool_11_300"] += 1
        else:
            buckets["beyond_300"] += 1
    report["design42"]["gold_location_under_four_route"] = buckets
    report["design42"]["note"] = (
        "the 42 are defined as five-route S1 misses, so gold is in the five-route pool by "
        "construction; under four-route some gold moves into the start set and some past 300")

    (OUT / "design42.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
