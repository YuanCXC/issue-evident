"""110 diagnostics on the frozen features: which signal actually ranks gold, and in which regime
does the proposed judgment rule apply?

Reads only runs/s2-recovery/110-judgment-rule/20261123-judgment/features.jsonl and picks.jsonl.
No snapshots, no model calls.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment"
PICKS = 5


def main():
    tasks = [json.loads(l) for l in open(OUT / "features.jsonl", encoding="utf-8") if l.strip()]
    picks = {json.loads(l)["iid"]: json.loads(l)
             for l in open(OUT / "picks.jsonl", encoding="utf-8") if l.strip()}
    tasks.sort(key=lambda t: t["iid"])

    # ---- 1. single-feature ordering: how far down does gold sit under each signal alone?
    towers = {
        "s1_order": lambda c: (-c["f_s1"], c["s1_rank"]),
        "func_order": lambda c: (-c["f_func"], c["s1_rank"]),
        "import_then_s1": lambda c: (-c["imp"], -c["f_s1"], c["s1_rank"]),
    }
    reach = {}
    for name, key in towers.items():
        ranks = []
        for task in tasks:
            order = sorted(task["candidates"], key=key)
            gold = set(task["gold"])
            pos = next((i + 1 for i, c in enumerate(order) if c["path"] in gold), None)
            ranks.append(pos)
        got = [r for r in ranks if r]
        reach[name] = {
            "hits_at_5": sum(1 for r in got if r <= PICKS),
            "hits_at_10": sum(1 for r in got if r <= 10),
            "hits_at_20": sum(1 for r in got if r <= 20),
            "gold_rank_median": sorted(got)[len(got) // 2],
        }

    # ---- 2. the intended regime: tasks whose gold is BOTH import-adjacent and function-relevant
    groups = {"gold_both": [], "gold_neither_feature": [], "all": []}
    for task in tasks:
        gold = set(task["gold"])
        hit = {c["path"]: c for c in task["candidates"] if c["path"] in gold}
        if not hit:
            continue
        cand = next(iter(hit.values()))
        both = bool(cand["imp"]) and cand["f_func"] > 0
        groups["all"].append(task["iid"])
        groups["gold_both" if both else "gold_neither_feature"].append(task["iid"])

    by_group = {}
    for label, iids in groups.items():
        if not iids:
            continue
        row = {"tasks": len(iids)}
        for arm in ("sr_next5", "func_proj", "dir_import", "interaction", "control"):
            row[arm] = sum(1 for iid in iids if picks[iid]["hits"][arm])
        by_group[label] = row

    # ---- 3. how crowded is each signal? how many pool files clear the bar
    crowded = Counter()
    for task in tasks:
        crowded["pool"] += len(task["candidates"])
        crowded["imp"] += sum(c["imp"] for c in task["candidates"])
        crowded["f_func_positive"] += sum(1 for c in task["candidates"] if c["f_func"] > 0)

    # ---- 4. does a file's best function rank reward large files? gold vs non-gold
    #      (a file with many functions gets a better best-of-N by chance)
    contrast = {"gold": [], "other": []}
    for task in tasks:
        gold = set(task["gold"])
        for c in task["candidates"]:
            bucket = "gold" if c["path"] in gold else "other"
            contrast[bucket].append(c["f_func"])
    spread = {k: {"n": len(v),
                  "positive_rate": round(sum(1 for x in v if x > 0) / max(1, len(v)), 4),
                  "mean_f_func": round(sum(v) / max(1, len(v)), 6)} for k, v in contrast.items()}

    summary = {
        "single_feature_reach": reach,
        "by_regime": by_group,
        "signal_crowding": dict(crowded),
        "gold_vs_other_f_func": spread,
    }
    (OUT / "diagnostics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
