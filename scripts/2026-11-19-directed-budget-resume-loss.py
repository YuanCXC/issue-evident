"""Zero-call loss decomposition for 059: pool / show / select, per missed target."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_loss", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    manifest = d.load(out / "manifest.json")
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    details = []
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        seeds = set(p["online"]["seeds"])
        miss = set(originals[iid]["gold_files"]) - seeds
        if not miss:
            continue
        pool_paths = [c["path"] for c in p["candidates"]]
        base_paths = {c["path"] for c in p["online"]["cards"]}
        scores = {int(k): v for k, v in d.load(out / "plans" / (iid + ".json"))["scores"].items()}
        for target in sorted(miss):
            entry = {"iid": iid, "target": target,
                     "in_frozen_pool": target in pool_paths,
                     "pool_rank": pool_paths.index(target) + 1 if target in pool_paths else None,
                     "in_base_cards": target in base_paths,
                     "model_score": scores.get(next((c["id"] for c in p["candidates"] if c["path"] == target), None)),
                     "arms": {}}
            for arm in b.ARMS:
                s = row["arms"][arm]["sets"]
                entry["arms"][arm] = {"read": target in row["arms"][arm]["reads"],
                                     "shown": target in s["shown_hits"],
                                     "selected_at5": target in s["selected_hits_at5"],
                                     "selected_at10": target in set(row["arms"][arm]["ranking"][:10])}
            details.append(entry)
    stages = {"outside_pool": 0, "in_pool_unscored": 0, "in_pool_scored": 0}
    for e in details:
        if not e["in_frozen_pool"]:
            stages["outside_pool"] += 1
        elif e["model_score"] is None:
            stages["in_pool_unscored"] += 1
        else:
            stages["in_pool_scored"] += 1
    per_arm = {}
    for arm in b.ARMS:
        per_arm[arm] = {
            "shown": sum(e["arms"][arm]["shown"] for e in details),
            "selected_at5": sum(e["arms"][arm]["selected_at5"] for e in details),
            "selected_at10": sum(e["arms"][arm]["selected_at10"] for e in details),
            "read": sum(e["arms"][arm]["read"] for e in details),
            "shown_not_selected_at5": sorted(e["target"] for e in details
                                             if e["arms"][arm]["shown"] and not e["arms"][arm]["selected_at5"]),
            "never_shown": sorted(e["target"] for e in details if not e["arms"][arm]["shown"])}
    result = {"tasks_with_missed_target": len({e["iid"] for e in details}),
              "missed_targets": len(details), "pool_stage": stages,
              "per_arm": per_arm, "details": details, "api_calls": 0,
              "script_sha256": d.digest(Path(__file__))}
    m.save(out / "loss-decomposition.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "details"}, ensure_ascii=False, indent=2))
    print()
    for e in details:
        print(e["iid"], "|", e["target"], "| pool_rank", e["pool_rank"], "| score", e["model_score"],
              "| shown", {k: v["shown"] for k, v in e["arms"].items()},
              "| at5", {k: v["selected_at5"] for k, v in e["arms"].items()})


if __name__ == "__main__":
    main()