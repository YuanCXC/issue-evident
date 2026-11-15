# -*- coding: utf-8 -*-
"""DB payload / evidence_units 结构探针（只读，不写任何文件）。"""
from __future__ import annotations
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.config.paths import PATHS  # noqa: E402

con = sqlite3.connect(PATHS.db, uri=True)
print("tables", [r[0] for r in con.execute("select name from sqlite_master where type='table'")])
for t in ("snapshot_file_memberships", "file_versions", "evidence_units"):
    try:
        print(t, "cols", [r[1] for r in con.execute(f"pragma table_info({t})")])
    except Exception as e:
        print(t, "ERR", e)

sid = con.execute(
    "select snapshot_id from snapshot_file_memberships limit 1").fetchone()[0]
print("sample_sid", sid)
row = con.execute(
    "select m.path, f.payload_json from snapshot_file_memberships m "
    "join file_versions f on f.file_version_id=m.file_version_id "
    "where m.snapshot_id=? and m.path like '%.py' limit 1", (sid,)).fetchone()
print("sample_path", row[0])
d = json.loads(row[1])
print("payload_keys", sorted(d.keys()))
print("content_len", len(d.get("content") or ""))
print("imports_sample", (d.get("imports") or [])[:2])
eu = con.execute(
    "select e.payload_json, e.unit_type from evidence_units e "
    "join snapshot_file_memberships m on m.file_version_id=e.file_version_id "
    "where m.snapshot_id=? and m.path like '%.py' limit 3", (sid,)).fetchall()
for pj, ut in eu:
    ed = json.loads(pj)
    print("eu_type", ut, "keys", sorted(ed.keys()), "sample", {k: ed[k] for k in list(ed)[:4]})
