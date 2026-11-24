"""073c zero-call: exact binding as a re-ranker, full population, paired.

073's order is "voted files first (by vote count), then the remaining pool in S1 order". That
is a legitimate composite: the signal promotes files, S1 fills the rest. The earlier hit@k
reading mixed this with a degenerate artifact, so this recomputes the composite on all 42
tasks against S1 order alone, per budget, with a sign test and bootstrap interval.

It also reports the ceiling: the signal can only ever fire on the tasks it covers, so the
maximum attainable gain is bounded by `covered`.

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
    covered = sum(1 for r in rows for t in r["gold_targets"] if r["target_votes"].get(t))
    result = {"tasks": len(rows), "covered_targets": covered,
              "ceiling_note": "the channel can only fire on covered targets", "budgets": {}}
    for k in (5, 10, 20, 50):
        diffs, wins, losses = [], 0, 0
        a_total = b_total = 0
        for r in rows:
            s1 = pool[r["iid"]]["target_rank_in_pool"]
            a = sum(hit(r["arms"]["exact_bind"]["gold_ranks"].get(t), k) for t in r["gold_targets"])
            b = sum(hit(s1.get(t), k) for t in r["gold_targets"])
            a_total += a
            b_total += b
            diffs.append(a - b)
            wins += a > b
            losses += a < b
        result["budgets"][str(k)] = {
            "composite": a_total, "s1_order": b_total,
            "wins": wins, "losses": losses, "ties": len(rows) - wins - losses,
            "sign_p": sign_test(wins, losses),
            "mean_diff": round(sum(diffs) / len(diffs), 3),
            "ci": bootstrap(diffs),
        }
    (OUT / "composite.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()