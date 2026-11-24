"""074b zero-call: analyse the two-arm evidence experiment.

Reads the persisted picks and asks three separate questions:

  1. does skeleton evidence beat paths alone          (B vs A, paired)
  2. does either arm beat S1 continuation at 5        (B/A vs 7/42)
  3. how much of each arm's score is position-following, i.e. picking the first five
     candidates in the frozen order

Question 3 matters because the candidate list is given in S1 order and the instruction calls
position "a weak prior". If an arm mostly picks early positions, its hits are the S1 baseline
wearing the model's name.

Gold scores only; no model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import statistics

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
RNG = random.Random(20261120)
ARMS = ("paths", "evidence")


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


def main():
    rows = [json.loads(line) for line in (OUT / "rows.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    inputs = {r["iid"]: r for r in
              (json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUT / "inputs").iterdir()))}
    result = {"tasks": len(rows), "arms": {}}

    for arm in ARMS:
        picks = [r["arms"][arm]["picks"] for r in rows]
        hit = [1 if r["arms"][arm]["hit"] else 0 for r in rows]
        # position statistics: where in the frozen candidate order do the picks sit
        positions = []
        for r, p in zip(rows, picks):
            order = [c["path"] for c in inputs[r["iid"]]["candidates"]]
            index = {path: i + 1 for i, path in enumerate(order)}
            positions += [index[x] for x in p if x in index]
        # overlap with the naive "take the first five" answer
        same_as_prefix = 0
        overlap_counts = []
        for r, p in zip(rows, picks):
            order = [c["path"] for c in inputs[r["iid"]]["candidates"]][:5]
            overlap = len(set(p) & set(order))
            overlap_counts.append(overlap)
            if overlap == 5:
                same_as_prefix += 1
        result["arms"][arm] = {
            "hit_tasks": sum(hit),
            "picks_total": sum(len(p) for p in picks),
            "pick_position_median": statistics.median(positions) if positions else None,
            "picks_in_first_10": sum(1 for x in positions if x <= 10),
            "picks_in_first_20": sum(1 for x in positions if x <= 20),
            "identical_to_first_five": same_as_prefix,
            "overlap_with_first_five_median": statistics.median(overlap_counts),
        }

    a = [1 if r["arms"]["evidence"]["hit"] else 0 for r in rows]
    b = [1 if r["arms"]["paths"]["hit"] else 0 for r in rows]
    diffs = [x - y for x, y in zip(a, b)]
    wins = sum(1 for d in diffs if d > 0)
    losses = sum(1 for d in diffs if d < 0)
    result["question1_evidence_vs_paths"] = {
        "evidence": sum(a), "paths": sum(b),
        "wins": wins, "losses": losses, "ties": len(rows) - wins - losses,
        "sign_p": sign_test(wins, losses), "ci": bootstrap(diffs),
        "mean_diff": round(sum(diffs) / len(diffs), 3),
    }
    result["question2_vs_s1"] = {
        arm: {"arm": sum(1 for r in rows if r["arms"][arm]["hit"]),
              "s1_at_5": 7, "delta": sum(1 for r in rows if r["arms"][arm]["hit"]) - 7,
              "exact_binomial_p": None}
        for arm in ARMS
    }
    # two-sided exact binomial against a fixed 7/42 success rate, per arm
    from math import comb
    for arm in ARMS:
        k = sum(1 for r in rows if r["arms"][arm]["hit"])
        n = len(rows)
        p0 = 7 / 42
        tail = sum(comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(0, k + 1))
        upper = sum(comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(k, n + 1))
        result["question2_vs_s1"][arm]["exact_binomial_p"] = round(min(1.0, 2 * min(tail, upper)), 4)
    # task-level detail for the discordant pairs
    result["discordant"] = [
        {"iid": r["iid"],
         "paths_hit": r["arms"]["paths"]["hit"], "evidence_hit": r["arms"]["evidence"]["hit"],
         "paths_picks": r["arms"]["paths"]["picks"], "evidence_picks": r["arms"]["evidence"]["picks"]}
        for r in rows if r["arms"]["paths"]["hit"] != r["arms"]["evidence"]["hit"]
    ]
    (OUT / "analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "discordant"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()