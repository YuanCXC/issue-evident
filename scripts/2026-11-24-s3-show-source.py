"""打印某题某文件里若干函数的源码（用于人工核对 118 的两条路径）。

用法：
  python scripts/2026-11-24-s3-show-source.py django__django-14667 django/db/models/query.py _defer
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"


def main():
    iid, path = sys.argv[1], sys.argv[2]
    names = sys.argv[3:]
    with sqlite3.connect(P0.DB, uri=True) as conn:
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid, query_mode="single")
        w.build(terms, q_text=text)
        snapshot = w.snapshot_id
        row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                           (snapshot,)).fetchone()
        repo = Repository(conn, snapshot, row[0], row[1])
        src = repo.source[path].splitlines()
        print(f"{iid} :: {path}  ({len(src)} lines)")
        for sym in repo.symbols.values():
            if sym.path != path:
                continue
            if names and not any(n in sym.name for n in names):
                continue
            print("=" * 78)
            print(f"{sym.name}   lines {sym.start}-{sym.end}   kind={sym.kind}")
            print("=" * 78)
            print("\n".join(src[sym.start - 1:sym.end]))
            print()
        w.close()


if __name__ == "__main__":
    main()
