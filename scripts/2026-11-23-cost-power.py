"""Cost and power of validating the path arm on the independent population.

Facts already measured (zero-call):
  - 1994 independent test-split tasks resolve to a snapshot, none in the 42 design set
  - 1426 of them have exactly one gold file, matching the 42's shape
  - of those 1426, four-route S1 puts the gold outside the top 10 for 229 -> the population
  - on the 42, four-route-only S1 differs from the frozen five-route S1: top-10 membership
    agrees on 276/299 overall, seed sets identical on only 42/299, mean overlap 7.84 of 10
  - 045 paid 4,059,781 prompt tokens for 300 R5 calls = 13,533 per task
  - 100's path arm paid 1,450 prompt tokens per pick

This script turns those into the two design options the plan can actually run, with cost and
detectable effect. No model calls.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POP = ROOT / "runs/s2-recovery/107-independent-population/20261123-estimate/rows.jsonl"
GAP = ROOT / "runs/s2-recovery/106-independent-shape/20261123-s1gap/s1gap.json"
OUT = ROOT / "runs/s2-recovery/107-independent-population/20261123-estimate"

R5_PER_TASK = 4059781 / 300
PICK_PER_TASK = 1450
ZA, ZB = 1.959963985, 0.841621234


def mcnemar_n(discordant, delta):
    return (ZA * math.sqrt(discordant) + ZB * math.sqrt(max(1e-9, discordant - delta ** 2))) ** 2 / delta ** 2


def min_detectable(n, discordant):
    """Smallest delta a paired binary test can detect at n tasks."""
    lo, hi = 1e-6, discordant ** 0.5
    for _ in range(200):
        mid = (lo + hi) / 2
        if mcnemar_n(discordant, mid) <= n:
            hi = mid
        else:
            lo = mid
    return hi


def main():
    rows = [json.loads(l) for l in open(POP, encoding="utf-8")]
    gap = json.loads(GAP.read_text(encoding="utf-8"))
    population = [r for r in rows if r["in_population"]]
    n_pop = len(population)
    n_all = len(rows)

    discordant = 0.238     # measured in 100 on 41 pairs in the 42-task set
    report = {
        "independent_pool": {
            "resolved_tasks": 1994,
            "exactly_one_gold": n_all,
            "in_population": n_pop,
            "population_rate": round(n_pop / n_all, 4),
        },
        "frozen_s1_gap": {
            "top10_membership_agrees_of_299": gap["top10_membership_agrees"],
            "frozen_hits": gap["frozen_hits"],
            "four_route_hits": gap["four_only_hits"],
            "seed_sets_identical_of_299": gap["seed_sets_identical"],
            "mean_top10_overlap": gap["mean_top10_overlap"],
        },
        "options": {},
    }

    # Option A: reproduce the frozen S1 exactly -> needs R5 on every task it must define
    r5_all = R5_PER_TASK * n_all
    r5_pop = R5_PER_TASK * n_pop
    pick_pop = PICK_PER_TASK * n_pop
    report["options"]["A_frozen_s1_two_calls"] = {
        "what": "pay R5 to rebuild the frozen five-route S1, then one pick call per task",
        "prompt_tokens_to_define_population": round(r5_all),
        "prompt_tokens_for_picks": round(pick_pop),
        "prompt_tokens_total": round(r5_all + pick_pop),
        "calls": n_all + n_pop,
        "caveat": "R5 must run on all 1426 because the population itself is defined by the "
                  "frozen S1; running it only on the 229 four-route candidates assumes the "
                  "two definitions coincide, which they do 276/299 of the time",
        "prompt_tokens_if_r5_only_on_population": round(r5_pop + pick_pop),
    }
    # Option B: accept four-route S1 -> one call per task, but not the frozen scheme
    report["options"]["B_four_route_s1_one_call"] = {
        "what": "accept the four-route S1 as the table source, then one pick call per task",
        "prompt_tokens_total": round(pick_pop),
        "calls": n_pop,
        "caveat": "this is NOT the frozen S1: on the 42 it yields 240 hits instead of 257 and "
                  "identical seed sets on only 42 of 299 tasks",
    }
    # Option C: zero-call, mechanical only
    report["options"]["C_mechanical_only"] = {
        "what": "compare the three mechanical methods on the same 229 tasks, no model call",
        "prompt_tokens_total": 0,
        "calls": 0,
        "gives": "a clean independent reading of the mechanical baselines, but says nothing "
                 "about whether the model call adds anything",
    }

    # power: what each n can detect
    report["power"] = {
        "assumed_discordant": discordant,
        "n_42": {"min_net_detectable": round(min_detectable(42, discordant) * 42, 1)},
        "n_229": {"min_net_detectable": round(min_detectable(n_pop, discordant) * n_pop, 1),
                  "as_fraction": round(min_detectable(n_pop, discordant), 4)},
        "tasks_needed_for_gains": {
            f"+{k}": int(math.ceil(mcnemar_n(discordant, k / 42))) for k in (1, 2, 3, 5, 9)
        },
    }
    report["full_42_equivalent"] = {
        "note": "on the 42, the path arm beat the best mechanical baseline by 9 hits out of 42",
        "as_fraction": round(9 / 42, 4),
        "tasks_needed_for_that_effect": int(math.ceil(mcnemar_n(discordant, 9 / 42))),
    }

    (OUT / "cost_power.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
