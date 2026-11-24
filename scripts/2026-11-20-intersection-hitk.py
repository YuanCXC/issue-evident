"""071b zero-call: read hit@k off the persisted 071 per-file memberships.

071 stored, for every one of the 290 pool files, whether it fired the symbol signal and
whether an issue-mentioning test imported it, plus each target's rank in the intersection
and in the raw S1 order. That is enough to read the intersection as a candidate list at any
budget without rebuilding snapshots. Gold scores only. No model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290"


def hit(rank, k):
    return rank is not None and rank <= k


def main():
    rows = [json.loads(line) for line in ROWS.read_text(encoding="utf-8").splitlines() if line.strip()]
    ks = (5, 10, 15, 20, 30, 40, 60)
    result = {"tasks": len(rows), "arms": {}, "conditional": {}}
    for k in ks:
        inter = sum(1 for r in rows for t in r["gold_targets"] if hit(r["target_rank_in_intersection"].get(t), k))
        pool = sum(1 for r in rows for t in r["gold_targets"] if hit(r["target_rank_in_pool"].get(t), k))
        w = sum(1 for r in rows
                if sum(hit(r["target_rank_in_intersection"].get(t), k) for t in r["gold_targets"])
                > sum(hit(r["target_rank_in_pool"].get(t), k) for t in r["gold_targets"]))
        l = sum(1 for r in rows
                if sum(hit(r["target_rank_in_intersection"].get(t), k) for t in r["gold_targets"])
                < sum(hit(r["target_rank_in_pool"].get(t), k) for t in r["gold_targets"]))
        result["arms"][str(k)] = {"intersection": inter, "s1_order": pool, "win": w, "loss": l,
                                  "tie": len(rows) - w - l}
    # Only the tasks where the intersection actually contains the target (n=33): does the
    # compressed list put it near the top, or merely somewhere inside?
    sub = [r for r in rows if any((r["target_member"].get(t) or {}).get("symbol")
                                  and (r["target_member"].get(t) or {}).get("test")
                                  for t in r["gold_targets"])]
    ranks = [r["target_rank_in_intersection"][t] for r in sub for t in r["gold_targets"]
             if r["target_rank_in_intersection"].get(t)]
    result["conditional"] = {
        "tasks_with_target_in_intersection": len(sub),
        "target_rank_in_intersection": {"median": statistics.median(ranks), "min": min(ranks),
                                        "max": max(ranks)},
        "arms": {str(k): {"intersection": sum(1 for r in sub for t in r["gold_targets"]
                                              if hit(r["target_rank_in_intersection"].get(t), k)),
                          "s1_order": sum(1 for r in sub for t in r["gold_targets"]
                                          if hit(r["target_rank_in_pool"].get(t), k))}
                 for k in ks},
    }
    sizes = [r["intersection_size"] for r in rows]
    result["intersection_size"] = {"median": statistics.median(sizes), "min": min(sizes), "max": max(sizes)}
    result["compression_ratio_median"] = statistics.median(
        [r["intersection_size"] / r["pool"] for r in rows])
    (OUT / "hitk.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()