"""Screen-then-verify: how much does free four-route screening retain?

The previous round said swapping out R5 changes the candidate table itself. That was measured
on the top-10 start set and is true there, but this stage works on files 11-300, and that pool
is far more stable. This quantifies the consequence: four-route S1 is free, so it can be used
to SCREEN which tasks are worth paying R5 on, and the loss from screening can be estimated.

Measured inputs:
  - 42 design tasks: of 42 five-route misses, 39 are also four-route misses
  - 1426 independent single-gold tasks: 229 are four-route misses
  - 045 charged 13533 prompt tokens per R5 call, 100 charged 1450 per pick call
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE42 = ROOT / "runs/s2-recovery/108-stage-scope/20261123-scope/design42.json"
POP = ROOT / "runs/s2-recovery/107-independent-population/20261123-estimate/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/108-stage-scope/20261123-scope"

R5 = 4059781 / 300
PICK = 1450


def main():
    d42 = json.loads(SCOPE42.read_text(encoding="utf-8"))["design42"]
    rows = [json.loads(l) for l in open(POP, encoding="utf-8")]
    four_pop = [r for r in rows if r["in_population"]]

    # screening recall measured on the 42: of five-route misses, how many four-route misses
    screen_recall = d42["gold_in_four_route_pool"] / d42["tasks"]
    est_true_pop = int(len(four_pop) * screen_recall)

    a_prime = {
        "step_1_screen": {"cost": 0, "tasks_in": len(rows), "tasks_out": len(four_pop),
                          "recall_estimate": round(screen_recall, 3)},
        "step_2_r5_on_screened": {"cost": round(len(four_pop) * R5), "calls": len(four_pop)},
        "step_3_filter_to_true_population": {"tasks": est_true_pop},
        "step_4_pick": {"cost": round(est_true_pop * PICK), "calls": est_true_pop},
        "total_prompt_tokens": round(len(four_pop) * R5 + est_true_pop * PICK),
        "total_calls": len(four_pop) + est_true_pop,
        "undetected_residue": len(rows) - est_true_pop,
        "note": "screened-out tasks are never verified, so five-route population tasks that "
                "four-route S1 hides are lost; measured loss is about 7 percent on the 42",
    }
    full = {
        "cost": round(len(rows) * R5 + int(len(rows) * 0.1606) * PICK),
        "calls": len(rows) + int(len(rows) * 0.1606),
        "note": "R5 on every task, no screening, no residue",
    }
    report = {
        "screening_recall_measured_on_42": round(screen_recall, 4),
        "four_route_population": len(four_pop),
        "estimated_five_route_population": est_true_pop,
        "option_A_prime_screen_then_verify": a_prime,
        "option_A_full_r5": full,
        "correction": (
            "the earlier statement that swapping R5 changes the candidate table itself is "
            "overstated for this stage: the 11-300 pool is 0.973 Jaccard stable (min 0.901) "
            "on the 42 and 0.969 on all 299. What changes is the 1-10 start set (7.79/10 "
            "overlap). Since this stage only picks from 11-300, the pool barely moves; three "
            "of the 42 move their gold into the four-route start set and therefore leave the "
            "population, which is the 7 percent residue above."),
    }
    (OUT / "screening.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
