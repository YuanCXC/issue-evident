"""Zero-call structural check for 059: which set is read vs which set is selectable?

The read allocation samples the 056 action candidates; the final call selects from
the 054 base cards plus expansion-appended cards. If those sets barely overlap, the
read budget has almost no channel to change the outcome.
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_struct", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    overlap, channels, cap_hits, gold_channel = [], Counter(), [], Counter()
    per_arm_added_gold = {arm: Counter() for arm in b.ARMS}
    truncated = {arm: [] for arm in b.ARMS}
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        base = {c["path"] for c in p["online"]["cards"]}
        cand = {c["path"] for c in p["candidates"]}
        seeds = set(p["online"]["seeds"])
        miss = set(originals[iid]["gold_files"]) - seeds
        overlap.append({"iid": iid, "base": len(base), "candidates": len(cand),
                        "intersection": len(base & cand), "readable_only": len(cand - base)})
        for arm in b.ARMS:
            final = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
            shown = {c["path"] for c in final["cards"]}
            added = shown - base
            reach = set(final["reachable"])
            full_appended = len(reach - base)
            channels["appended_cards"] += len(added)
            channels["reachable_not_base"] += full_appended
            if full_appended > len(added):
                truncated[arm].append({"iid": iid, "reachable_not_base": full_appended,
                                       "appended": len(added), "dropped": full_appended - len(added)})
            for target in miss:
                if target in added:
                    per_arm_added_gold[arm]["in_appended"] += 1
                if target in base:
                    per_arm_added_gold[arm]["in_base"] += 1
                if target in reach and target not in base and target not in added:
                    per_arm_added_gold[arm]["reachable_but_truncated"] += 1
    result = {
        "tasks": len(rows),
        "base_vs_candidate_overlap": {
            "base_cards_median": statistics.median(x["base"] for x in overlap),
            "candidates_median": statistics.median(x["candidates"] for x in overlap),
            "intersection_median": statistics.median(x["intersection"] for x in overlap),
            "intersection_total": sum(x["intersection"] for x in overlap),
            "candidates_total": sum(x["candidates"] for x in overlap),
            "fraction_of_readable_candidates_visible_without_reading": round(
                sum(x["intersection"] for x in overlap) / sum(x["candidates"] for x in overlap), 4),
            "details": overlap},
        "channel_totals": dict(channels),
        "gold_channel": {arm: dict(v) for arm, v in per_arm_added_gold.items()},
        "truncation": {arm: {"tasks": len(v), "max_dropped": max((x["dropped"] for x in v), default=0),
                             "details": v} for arm, v in truncated.items()},
        "api_calls": 0, "script_sha256": d.digest(Path(__file__))}
    m.save(out / "structural-check.json", result)
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("truncation",)}, ensure_ascii=False, indent=2)[:4000])
    print()
    for arm, v in truncated.items():
        print(arm, "truncated tasks", len(v), "dropped", [x["dropped"] for x in v])


if __name__ == "__main__":
    main()