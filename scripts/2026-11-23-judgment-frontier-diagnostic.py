"""110 within-frontier diagnostic: the judgment rule was meant to ORDER the import frontier so
gold surfaces in the top five. This measures whether function relevance can do that ordering at
all, separately from whether the frontier contains gold.

Reads only features.jsonl. No snapshots, no model calls.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment"
PICKS = 5


def main():
    tasks = [json.loads(l) for l in open(OUT / "features.jsonl", encoding="utf-8") if l.strip()]
    tasks.sort(key=lambda t: t["iid"])

    # ---- 1. the frontier's headroom: gold present vs gold surfaced by S1 order
    contain, surface, neither = 0, 0, 0
    frontier_sizes = []
    for task in tasks:
        gold = set(task["gold"])
        front = [c for c in task["candidates"] if c["imp"]]
        frontier_sizes.append(len(front))
        in_front = any(c["path"] in gold for c in front)
        if in_front:
            contain += 1
            # S1 order inside the frontier == dir_import
            ordered = sorted(front, key=lambda c: c["s1_rank"])
            if any(c["path"] in gold for c in ordered[:PICKS]):
                surface += 1
        else:
            neither += 1

    # ---- 2. within the frontier, does f_func separate gold from the rest?
    gold_vals, other_vals = [], []
    within_ranks = {"f_func": [], "s1": []}
    both_regime = 0
    for task in tasks:
        gold = set(task["gold"])
        front = [c for c in task["candidates"] if c["imp"]]
        if not front:
            continue
        # only count tasks whose gold is actually in the frontier
        if not any(c["path"] in gold for c in front):
            continue
        both_regime += 1
        for c in front:
            (gold_vals if c["path"] in gold else other_vals).append(c["f_func"])
        for name, key in (("f_func", lambda c: (-c["f_func"], c["s1_rank"])),
                          ("s1", lambda c: c["s1_rank"])):
            ordered = sorted(front, key=key)
            pos = next((i + 1 for i, c in enumerate(ordered) if c["path"] in gold), None)
            within_ranks[name].append(pos)

    def stats(vals, ranks):
        got = [r for r in ranks if r]
        return {
            "hit_at_5": sum(1 for r in got if r <= PICKS),
            "median_rank": sorted(got)[len(got) // 2] if got else None,
            "n": len(got),
            "gold_mean_f_func": round(sum(vals[0]) / max(1, len(vals[0])), 6) if vals[0] else None,
            "other_mean_f_func": round(sum(vals[1]) / max(1, len(vals[1])), 6) if vals[1] else None,
        }

    # ---- 3. rank correlation between f_func and s1 inside the frontier
    from scipy.stats import spearmanr
    xs, ys = [], []
    for task in tasks:
        front = [c for c in task["candidates"] if c["imp"]]
        for c in front:
            xs.append(c["f_func"])
            ys.append(-c["s1_rank"])
    rho = spearmanr(xs, ys)

    summary = {
        "frontier_headroom": {
            "tasks_gold_in_frontier": contain,
            "tasks_dir_import_surfaces_at_5": surface,
            "tasks_gold_outside_frontier": neither,
            "frontier_size_median": sorted(frontier_sizes)[len(frontier_sizes) // 2],
        },
        "within_frontier_ordering": {
            "tasks": both_regime,
            "by_f_func": stats((gold_vals, other_vals), within_ranks["f_func"]),
            "by_s1_rank": {
                "hit_at_5": sum(1 for r in within_ranks["s1"] if r and r <= PICKS),
                "median_rank": sorted([r for r in within_ranks["s1"] if r])[
                    len([r for r in within_ranks["s1"] if r]) // 2],
                "n": len([r for r in within_ranks["s1"] if r]),
            },
        },
        "f_func_vs_s1_within_frontier": {
            "spearman_rho": round(float(rho.statistic), 4),
            "p": float(rho.pvalue),
            "n": len(xs),
        },
    }
    (OUT / "diagnostics-frontier.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
