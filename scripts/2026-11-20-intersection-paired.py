"""071c zero-call: paired significance for the intersection arms.

071 showed the intersection compresses the pool to a median 42% and covers 33/42 targets,
but coverage at matched budgets tracks plain S1 continuation. This puts a sign test and a
bootstrap interval on the per-task differences so the reading is not a raw count comparison.

Gold scores only. No model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290"
RNG = random.Random(20261120)


def sign_test(wins, losses):
    """Exact two-sided binomial p over discordant pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    counts = [1]
    for i in range(n):
        counts = [1] + [counts[j] + counts[j + 1] for j in range(len(counts) - 1)] + [1]
    tail = sum(c for c in counts if c <= counts[wins])
    return min(1.0, tail / (2 ** n))


def bootstrap(diffs, rounds=20000):
    means = []
    for _ in range(rounds):
        sample = [RNG.choice(diffs) for _ in diffs]
        means.append(sum(sample) / len(sample))
    means.sort()
    return means[int(0.025 * rounds)], means[int(0.975 * rounds)]


def hit(rank, k):
    return 1 if (rank is not None and rank <= k) else 0


def main():
    rows = [json.loads(line) for line in ROWS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 42, len(rows)
    result = {"tasks": len(rows), "budgets": {}}
    for k in (5, 10, 15, 20, 30, 40, 60):
        diffs, wins, losses = [], 0, 0
        for r in rows:
            a = sum(hit(r["target_rank_in_intersection"].get(t), k) for t in r["gold_targets"])
            b = sum(hit(r["target_rank_in_pool"].get(t), k) for t in r["gold_targets"])
            diffs.append(a - b)
            wins += a > b
            losses += a < b
        low, high = bootstrap(diffs)
        result["budgets"][str(k)] = {
            "intersection": sum(hit(r["target_rank_in_intersection"].get(t), k)
                                for r in rows for t in r["gold_targets"]),
            "s1_order": sum(hit(r["target_rank_in_pool"].get(t), k)
                            for r in rows for t in r["gold_targets"]),
            "wins": wins, "losses": losses, "ties": len(rows) - wins - losses,
            "sign_p": round(sign_test(wins, losses), 4),
            "mean_diff": round(sum(diffs) / len(diffs), 3),
            "ci": [round(low, 3), round(high, 3)],
        }
    result["compression_ratio_median"] = statistics.median(
        [r["intersection_size"] / r["pool"] for r in rows])
    result["intersection_size_median"] = statistics.median([r["intersection_size"] for r in rows])
    result["target_in_intersection"] = sum(
        1 for r in rows for t in r["gold_targets"]
        if (r["target_member"].get(t) or {}).get("symbol") and (r["target_member"].get(t) or {}).get("test"))
    (OUT / "paired.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()