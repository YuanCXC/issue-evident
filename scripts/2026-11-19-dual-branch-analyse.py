"""Post-run scope/compliance and loss audit for 056; never calls a model."""
from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dual056_analysis", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
m = d.m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    m.coverage.memguard.watch(2400)
    out = d.BASE / args.run_id
    assert d.load(out / "completion.json")["status"] == "complete"
    assert d.load(out / "verification.json")["status"] == "PASS"
    manifest = d.load(out / "manifest.json")
    originals, _, _, _ = m.corpus()
    records = m.rows(out / "rows.jsonl")
    details = []
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db:
        for record in records:
            iid = record["iid"]
            prepared = d.load(out / "inputs" / (iid + ".json"))
            offered = {a["path"] for a in prepared["actions"]}
            seeds = set(prepared["online"]["seeds"])
            paths = {row[0] for row in db.execute(
                "SELECT m.path FROM snapshot_file_memberships m JOIN file_versions f USING(file_version_id) "
                "WHERE m.snapshot_id=? AND f.status='materialized_searchable' AND m.path LIKE '%.py'",
                (prepared["snapshot_id"],))}
            proposed = m.json_object(record["plan_reply"]["event"]["text"]).get("directed", [])
            classified = []
            for value in proposed[:3]:
                path = value.get("path") if isinstance(value, dict) else None
                category = ("valid" if path in offered else "initial_file" if path in seeds
                            else "existing_test" if path in paths and m.coverage._is_test_path(path)
                            else "existing_unoffered" if path in paths else "unknown_path")
                classified.append({"path": path, "category": category})
            invalid = sum(value["category"] != "valid" for value in classified)
            assert invalid == record["invalid_directed_paths"]
            remaining = set(originals[iid]["gold_files"]) - seeds
            arms = {}
            for arm in d.ARMS:
                a = record["arms"][arm]
                inp = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
                shown = {card["path"] for card in inp["cards"]}
                precap = {card["path"] for card in prepared["online"]["cards"]} | set(inp["reachable"])
                arms[arm] = {"discovery_loss": sorted(remaining - precap),
                             "cap_loss": sorted((remaining & precap) - shown),
                             "selection_loss_at5": sorted((remaining & shown) - set(a["ranking"][:5]))}
            details.append({"iid": iid, "proposals": classified,
                            "has_valid_directed": any(x["category"] == "valid" for x in classified),
                            "changed_read_set": set(record["arms"]["global"]["reads"]) != set(record["arms"]["dual"]["reads"]),
                            "rejected_gold_paths": sorted(remaining & {x["path"] for x in classified if x["category"] != "valid"}),
                            "arms": arms})
            gc.collect()
            m.coverage.memguard.check(2400, iid)
    result = {"status": "PASS", "api_calls": 0, "groups": {}, "details": details}
    for name, iids in manifest["groups"].items():
        subset = [row for row in details if row["iid"] in iids]
        counts = Counter(value["category"] for row in subset for value in row["proposals"])
        result["groups"][name] = {"tasks": len(subset), "proposal_categories": dict(counts),
            "valid_directed_cases": sum(row["has_valid_directed"] for row in subset),
            "changed_read_sets": sum(row["changed_read_set"] for row in subset),
            "rejected_gold_paths": sum(len(row["rejected_gold_paths"]) for row in subset),
            "arms": {arm: {key: sum(len(row["arms"][arm][key]) for row in subset)
                           for key in ("discovery_loss", "cap_loss", "selection_loss_at5")} for arm in d.ARMS}}
    m.save(out / "branch-audit.json", result)
    print(json.dumps({key: value for key, value in result.items() if key != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
