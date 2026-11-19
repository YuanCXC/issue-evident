"""Zero-call attribution for 059: does the middle-read budget actually cause the gain?

Separates three layers for each recovered target:
  L1 pool      - the frozen 64 candidates already contain it (S2 without any read)
  L2 expansion - only the read-driven appended cards can show it
  L3 selection - it was shown; whether the final call picked it
No model calls; gold is used only for scoring, never for allocation.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_attr", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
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
    per_target, layer_counts, read_causality = [], {arm: {} for arm in b.ARMS}, {arm: {} for arm in b.ARMS}
    appended_from_reads, appended_total = 0, 0
    base_only_at5 = {arm: 0 for arm in b.ARMS}
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        seeds = set(p["online"]["seeds"])
        miss = set(originals[iid]["gold_files"]) - seeds
        base_paths = {c["path"] for c in p["online"]["cards"]}
        for arm in b.ARMS:
            final = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
            shown = {c["path"] for c in final["cards"]}
            appended = shown - base_paths
            appended_total += len(appended)
            appended_from_reads += sum(1 for x in appended if x in set(f"{r}" for r in final["reachable"]))
            # Selection restricted to base cards only: an upper bound for a zero-read S2.
            base_rank = [x for x in row["arms"][arm]["ranking"] if x in base_paths]
            base_only_at5[arm] += len(miss & set(base_rank[:5]))
        for target in sorted(miss):
            entry = {"iid": iid, "target": target, "in_pool": target in base_paths, "arms": {}}
            for arm in b.ARMS:
                final = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
                shown = {c["path"] for c in final["cards"]}
                ranking = row["arms"][arm]["ranking"]
                entry["arms"][arm] = {"shown": target in shown, "selected_at5": target in ranking[:5],
                                      "shown_without_read": target in base_paths}
            per_target.append(entry)
    for arm in b.ARMS:
        layer = {"recovered_at5": 0, "from_pool_only": 0, "needs_read_expansion": 0,
                 "shown_but_not_selected": 0, "never_shown": 0}
        for e in per_target:
            v = e["arms"][arm]
            if v["selected_at5"]:
                layer["recovered_at5"] += 1
                if v["shown_without_read"]:
                    layer["from_pool_only"] += 1
                else:
                    layer["needs_read_expansion"] += 1
            elif v["shown"]:
                layer["shown_but_not_selected"] += 1
            else:
                layer["never_shown"] += 1
        layer_counts[arm] = layer
    # Read causality: does the read set change the appended card set at all?
    for arm in b.ARMS:
        read_causality[arm] = {
            "tasks_with_appended_cards": sum(
                1 for row in rows
                if {c["path"] for c in d.load(out / "inputs" / (row["iid"] + "-" + arm + ".json"))["cards"]}
                - {c["path"] for c in d.load(out / "inputs" / (row["iid"] + ".json"))["online"]["cards"]})}
    result = {"tasks": len(rows), "missed_targets": len(per_target),
              "layer_attribution": layer_counts,
              "base_cards_only_at5": base_only_at5,
              "appended_cards": appended_total,
              "appended_cards_within_read_reach": appended_from_reads,
              "tasks_with_appended_cards": read_causality,
              "per_target": per_target, "api_calls": 0,
              "script_sha256": d.digest(Path(__file__))}
    m.save(out / "read-attribution.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "per_target"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()