"""073b zero-call: read 073 conditionally, separating signal from degenerate order.

073's hit@k is contaminated. With a median of 1.5 voted files, 11/42 tasks have no candidates
at all, so the ordering falls back to S1 and any "hit" there is S1's score, not the channel's.
@5 = 8 includes 3 targets that received no vote whatsoever.

The honest readings are:
  - coverage: how many targets receive a binding at all
  - among covered targets: the rank within the voted set, and whether that set is <= 5
  - the pool-boundary loss: votes that resolve to files outside the frozen 290 pool

Gold scores only. No model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "runs/s2-recovery/073-exact-binding/20261120-pool290/rows.jsonl"
POOLROWS = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/073-exact-binding/20261120-pool290"
RNG = random.Random(20261120)


def sign_test(wins, losses):
    n = wins + losses
    if n == 0:
        return None
    counts = [1]
    for _ in range(n):
        counts = [1] + [counts[j] + counts[j + 1] for j in range(len(counts) - 1)] + [1]
    tail = sum(c for c in counts if c <= counts[wins])
    return round(min(1.0, tail / (2 ** n)), 4)


def bootstrap(diffs, rounds=20000):
    means = []
    for _ in range(rounds):
        sample = [RNG.choice(diffs) for _ in diffs]
        means.append(sum(sample) / len(sample))
    means.sort()
    return round(means[int(0.025 * rounds)], 3), round(means[int(0.975 * rounds)], 3)


def hit(rank, k):
    return 1 if (rank is not None and rank <= k) else 0


def main():
    rows = [json.loads(line) for line in ROWS.read_text(encoding="utf-8").splitlines() if line.strip()]
    pool = {r["iid"]: r for r in
            (json.loads(line) for line in POOLROWS.read_text(encoding="utf-8").splitlines() if line.strip())}
    assert len(rows) == 42, len(rows)
    covered = [(r, t) for r in rows for t in r["gold_targets"] if r["target_votes"].get(t)]
    uncovered = [(r, t) for r in rows for t in r["gold_targets"] if not r["target_votes"].get(t)]
    sizes = [r["pool_files_with_reference"] for r in rows]
    result = {
        "tasks": len(rows),
        "coverage": {"bound": len(covered), "none": len(uncovered)},
        "candidate_size": {"median": statistics.median(sizes), "min": min(sizes), "max": max(sizes),
                           "tasks_with_zero": sum(1 for s in sizes if s == 0),
                           "tasks_at_most_5": sum(1 for s in sizes if s <= 5)},
        "votes_lost_outside_pool": sum(1 for r in rows
                                       if r["bound_votes_total"] > 0 and r["pool_files_with_reference"] == 0),
        "degenerate_hits": {},
        "covered_rank": {},
    }
    # Hits split by whether the target actually carried a vote: the difference is the artifact.
    for k in (5, 10, 20, 50):
        withv = sum(1 for r, t in covered if hit(r["arms"]["exact_bind"]["gold_ranks"].get(t), k))
        zerov = sum(1 for r, t in uncovered if hit(r["arms"]["exact_bind"]["gold_ranks"].get(t), k))
        result["degenerate_hits"][str(k)] = {"with_vote": withv, "zero_vote_artifact": zerov,
                                             "total_reported": withv + zerov}
    # Among covered targets: rank inside the voted set only, since that is the channel's output.
    ranks = sorted(r["arms"]["exact_bind"]["gold_ranks"][t] for r, t in covered
                   if r["arms"]["exact_bind"]["gold_ranks"].get(t))
    if ranks:
        result["covered_rank"] = {"n": len(ranks), "ranks": ranks, "median": statistics.median(ranks),
                                  "at_most_5": sum(1 for x in ranks if x <= 5),
                                  "at_most_10": sum(1 for x in ranks if x <= 10)}
    # Paired against S1 order, restricted to the covered subset where the channel has output.
    result["paired_covered_subset"] = {}
    for k in (5, 10, 20):
        diffs, wins, losses = [], 0, 0
        a_total = b_total = 0
        for r, t in covered:
            a = hit(r["arms"]["exact_bind"]["gold_ranks"].get(t), k)
            b = hit(pool[r["iid"]]["target_rank_in_pool"].get(t), k)
            a_total += a
            b_total += b
            diffs.append(a - b)
            wins += a > b
            losses += a < b
        result["paired_covered_subset"][str(k)] = {
            "exact_bind": a_total, "s1_order": b_total, "wins": wins, "losses": losses,
            "sign_p": sign_test(wins, losses), "ci": bootstrap(diffs) if diffs else None,
        }
    (OUT / "conditional.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()