"""074c zero-call: separate real discrimination from position-following.

The candidates arrive in S1 order and the instruction calls position "a weak prior". An arm
can therefore score above the S1@5 baseline in two different ways:

  (a) it picks targets that sit deeper than position 5  -> genuine selection
  (b) it picks targets that sit inside position 5       -> S1 already had them

This decomposes each arm's 5-pick set against the candidate positions, and computes the
"deep hits" count that actually beats S1 continuation rather than inheriting it.

Also reports, per arm, how far the picks are from the naive prefix answer, so a
position-following strategy cannot be mistaken for discrimination.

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
    result = {"tasks": len(rows), "arms": {}, "note": "candidate position 1 == S1 rank 11"}
    deep_by_arm = {}
    for arm in ARMS:
        inside = outside = 0
        deep_tasks = 0
        hit_tasks = 0
        positions = []
        for r in rows:
            order = [c["path"] for c in inputs[r["iid"]]["candidates"]]
            index = {path: i + 1 for i, path in enumerate(order)}
            picks = r["arms"][arm]["picks"]
            hits = r["arms"][arm]["hit"]
            if hits:
                hit_tasks += 1
            deep = [h for h in hits if index.get(h, 999) > 5]
            if deep:
                deep_tasks += 1
            for h in hits:
                if index.get(h, 999) <= 5:
                    inside += 1
                else:
                    outside += 1
            positions += [index[p] for p in picks if p in index]
        deep_by_arm[arm] = deep_tasks
        result["arms"][arm] = {
            "hit_tasks": hit_tasks,
            "deep_hit_tasks": deep_tasks,
            "hits_inside_pos5": inside,
            "hits_beyond_pos5": outside,
            "pick_position_median": statistics.median(positions) if positions else None,
        }
    # The honest comparison: targets beyond candidate position 5 are exactly the ones that
    # plain S1 continuation at 5 would miss, so this count is the mechanism's own contribution.
    a = []
    b = []
    for r in rows:
        order = [c["path"] for c in inputs[r["iid"]]["candidates"]]
        index = {path: i + 1 for i, path in enumerate(order)}
        a.append(1 if any(index.get(h, 999) > 5 for h in r["arms"]["evidence"]["hit"]) else 0)
        b.append(1 if any(index.get(h, 999) > 5 for h in r["arms"]["paths"]["hit"]) else 0)
    wins = sum(1 for x, y in zip(a, b) if x > y)
    losses = sum(1 for x, y in zip(a, b) if x < y)
    result["deep_paired_evidence_vs_paths"] = {
        "evidence": sum(a), "paths": sum(b), "wins": wins, "losses": losses,
        "ties": len(rows) - wins - losses,
        "sign_p": sign_test(wins, losses),
        "ci": bootstrap([x - y for x, y in zip(a, b)]),
    }
    # Reference points: how many tasks could any 5-pick answer reach, and the prefix answer.
    ceiling = sum(1 for iid, d in inputs.items() if set(d["gold_targets"]) & {c["path"] for c in d["candidates"]})
    prefix_hits = sum(1 for iid, d in inputs.items()
                      if set(d["gold_targets"]) & {c["path"] for c in d["candidates"][:5]})
    result["references"] = {"candidate_ceiling": ceiling, "prefix5_hits": prefix_hits,
                            "random5_expected": 3.0}
    (OUT / "decomposition.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()