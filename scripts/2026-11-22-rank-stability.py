"""Stability of the two readings that would actually decide a next round, still zero-call.

The 12-task repeat block is the only place where the same prompt was sent twice. This compares
how much each candidate metric moves across those two rounds, so the choice of main metric can
be made on measured stability rather than on the appeal of the metric.

Metrics compared, all per arm, main round vs repeat round:
  hit5       binary, 0/1
  mrr5       reciprocal of the kept rank when <= 5
  reads      files read before the first hit, capped at 5 (lower is better)
  rank1      binary, whether the first pick is gold

Reported per arm: number of tasks that changed, and mean absolute change. Lower is more stable.
Also reports, for the paired B-A difference, whether both rounds agree in sign.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/101-rank-diagnostic/20261122-rank42"
ARMS = ("paths", "source")
PICKS = 5


def metrics(picks, gold):
    rank = next((i for i, p in enumerate(picks, 1) if p in gold), None)
    return {
        "hit5": 1 if rank else 0,
        "mrr5": (1.0 / rank) if rank and rank <= PICKS else 0.0,
        "reads": rank if rank else PICKS,
        "rank1": 1 if rank == 1 else 0,
    }


def main():
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    replies = {}
    for p in (RUN / "replies").iterdir():
        iid, stage, _ = p.name.split(".", 2)
        replies[(iid, stage)] = json.loads(p.read_text(encoding="utf-8"))
    repeat = json.loads((RUN / "manifest.json").read_text(encoding="utf-8"))["repeat_iids"]

    keys = ("hit5", "mrr5", "reads", "rank1")
    report = {"tasks": len(repeat), "per_arm": {}, "paired_sign": {}}
    per_task = {}
    for iid in repeat:
        gold = set(entries[iid]["gold_targets"])
        cell = {}
        for arm in ARMS:
            for tag, stage in (("main", arm), ("again", f"{arm}~r")):
                picks = (replies.get((iid, stage)) or {}).get("picks") or []
                cell[f"{arm}_{tag}"] = metrics(picks, gold)
        per_task[iid] = cell

    for arm in ARMS:
        block = {}
        for key in keys:
            deltas = [abs(c[f"{arm}_again"][key] - c[f"{arm}_main"][key]) for c in per_task.values()]
            block[key] = {"changed_tasks": sum(1 for d in deltas if d > 0),
                          "mean_abs_change": round(statistics.mean(deltas), 4)}
        report["per_arm"][arm] = block

    for key in keys:
        agree = sum(1 for c in per_task.values()
                    if (c["source_main"][key] - c["paths_main"][key]) ==
                       (c["source_again"][key] - c["paths_again"][key]))
        report["paired_sign"][key] = {"both_rounds_agree": agree, "tasks": len(repeat)}

    # reading of the main round only, for reference
    report["main_round_means"] = {
        arm: {key: round(statistics.mean([c[f"{arm}_main"][key] for c in per_task.values()]), 4)
              for key in keys} for arm in ARMS}

    (OUT / "stability.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
