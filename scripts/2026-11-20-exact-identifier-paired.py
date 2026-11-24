"""072b zero-call: read the exact-identifier channel against S1 order, paired.

072 replaced 070's word-frequency test filter with an AST-level rule: a target is a candidate
only if an identifier the issue names is actually referenced inside a test function and that
test imports the target. This puts the paired reading on the same footing: per-task wins,
losses, sign test and a bootstrap interval versus plain S1 continuation.

Gold scores only. No model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "runs/s2-recovery/072-exact-identifier/20261120-pool290/rows.jsonl"
POOLROWS = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/072-exact-identifier/20261120-pool290"
RNG = random.Random(20261120)


def sign_test(wins, losses):
    n = wins + losses
    if n == 0:
        return 1.0
    counts = [1]
    for _ in range(n):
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
    pool = {r["iid"]: r for r in
            (json.loads(line) for line in POOLROWS.read_text(encoding="utf-8").splitlines() if line.strip())}
    assert len(rows) == 42, len(rows)
    result = {"tasks": len(rows), "budgets": {},
              "target_with_reference": sum(1 for r in rows for t in r["gold_targets"]
                                           if r["target_votes"].get(t)),
              "pool_files_with_reference_median": statistics.median(
                  [r["pool_files_with_reference"] for r in rows])}
    for k in (5, 10, 20, 50):
        diffs, wins, losses = [], 0, 0
        exact_total = s1_total = 0
        for r in rows:
            s1 = pool[r["iid"]]["target_rank_in_pool"]
            a = sum(hit(r["arms"]["exact_ident"]["gold_ranks"].get(t), k) for t in r["gold_targets"])
            b = sum(hit(s1.get(t), k) for t in r["gold_targets"])
            exact_total += a
            s1_total += b
            diffs.append(a - b)
            wins += a > b
            losses += a < b
        low, high = bootstrap(diffs)
        result["budgets"][str(k)] = {
            "exact_ident": exact_total, "s1_order": s1_total,
            "wins": wins, "losses": losses, "ties": len(rows) - wins - losses,
            "sign_p": round(sign_test(wins, losses), 4),
            "mean_diff": round(sum(diffs) / len(diffs), 3),
            "ci": [round(low, 3), round(high, 3)],
        }
    # Candidate compression: how many files does the exact rule actually keep?
    sizes = [r["pool_files_with_reference"] for r in rows]
    result["candidate_size"] = {"median": statistics.median(sizes), "min": min(sizes), "max": max(sizes),
                                "quartiles": [sorted(sizes)[i] for i in (0, 10, 21, 31, 41)]}
    result["compression_vs_pool_median"] = statistics.median(
        [r["pool_files_with_reference"] / r["pool"] for r in rows])
    # Compare against 070's word-frequency channel on the same tasks.
    try:
        old = json.loads((ROOT / "runs/s2-recovery/070-test-signal/20261120-pool290/summary.json").read_text(encoding="utf-8"))
        result["word_frequency_channel"] = {str(k): old["arms"]["test_mention"][str(k)] for k in (5, 10, 20, 50)}
        result["word_frequency_pool_files_median"] = statistics.median(
            [r["pool_files_imported_by_mentioning_tests"] for r in old["details"]])
        result["word_frequency_tests_median"] = old["tests_touching_issue_median"]
    except (OSError, KeyError):
        pass
    (OUT / "paired.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()