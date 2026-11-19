"""Audit full-catalog file/ID bindings, decoding, and matched pilot scores."""
from __future__ import annotations
import importlib.util
import json
from pathlib import Path, PurePosixPath
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("catalog_verify054", ROOT / "scripts/2026-11-19-cross-file-catalog.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
m = c.m


def main():
    m.coverage.memguard.watch(2400)
    originals, _, snapshots, _ = m.corpus()
    out = m.BASE / "20261119-full-catalog-qwen12"
    records = m.rows(out / "rows.jsonl")
    events = {e["iid"]: e for e in m.rows(out / "requests.jsonl")}
    audit = []
    for row in records:
        iid = row["iid"]
        saved = json.loads((out / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
        online = json.loads((m.BASE / "20261119-clean-offline299/inputs" / (iid + ".json")).read_text(encoding="utf-8"))
        payload = json.loads(saved["prompt"].split("\n", 1)[1])
        id_paths = saved["id_paths"]
        decoded_catalog = {}
        for directory, files in payload["catalog"]:
            for item in files:
                cid, name = item[:2]
                assert cid not in decoded_catalog
                decoded_catalog[cid] = str(PurePosixPath(directory) / name)
        assert [decoded_catalog[i] for i in range(1, len(id_paths)+1)] == id_paths
        assert id_paths[:len(online["cards"])] == [card["path"] for card in online["cards"]]
        assert {id_paths[i-1] for i in payload["initial_ids"]} == set(online["seeds"])
        event = events[iid]
        if event["status"] == "ok":
            ranking, invalid = m.selection(m.json_object(event["text"]), [{"path": p} for p in id_paths])
            rejected = [p for p in ranking if p in online["seeds"]]
            ranking = [p for p in ranking if p not in online["seeds"]]
            assert ranking == row["ranking"]
            assert invalid + len(rejected) == row["invalid_ids"]
        else:
            rejected, invalid = [], 0
        assert row["metrics"] == m.score(row["ranking"], originals[iid])
        audit.append({"iid": iid, "catalog_bindings_valid": True, "out_of_catalog_or_type_errors": invalid,
                      "initial_file_rejections": rejected, "at5": row["metrics"]["5"]})
    m.save(out / "decoder-audit.json", {"tasks": len(audit),
        "initial_file_rejections": sum(len(r["initial_file_rejections"]) for r in audit),
        "out_of_catalog_or_type_errors": sum(r["out_of_catalog_or_type_errors"] for r in audit), "rows": audit})
    # Confirm the default feasibility serialization still reproduces the saved example.
    iid = "django__django-11564"
    with closing(sqlite3.connect(m.coverage.PATHS.db, uri=True)) as db:
        full = [p for (p,) in db.execute(
            "SELECT m.path FROM snapshot_file_memberships m JOIN file_versions f USING(file_version_id) "
            "WHERE m.snapshot_id=? AND f.status='materialized_searchable' AND m.path LIKE '%.py' "
            "AND json_type(f.payload_json,'$.content')='text' ORDER BY m.path", (snapshots[iid],))
                if not m.coverage._is_test_path(p)]
    online = json.loads((m.BASE / "20261119-clean-offline299/inputs" / (iid + ".json")).read_text(encoding="utf-8"))
    example = json.loads((m.BASE / "20261119-catalog-feasibility/example-django-11564.json").read_text(encoding="utf-8"))
    assert c.prompt(online, full, 64) == example["prompt"]
    print(f"PASS {len(audit)} catalog bindings, preserved fine IDs, initial-file masks, independent scores, feasibility serialization")


if __name__ == "__main__":
    main()
