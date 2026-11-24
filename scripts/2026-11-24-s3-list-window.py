"""列出某题 15 个候选文件，以及这些文件里出现的函数名，供人工核对两个入口是否在窗内。

用法：
  python scripts/2026-11-24-s3-list-window.py django__django-14667 sphinx-doc__sphinx-8713
"""
from __future__ import annotations

import ast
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
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    with sqlite3.connect(P0.DB, uri=True) as conn:
        for iid in sys.argv[1:]:
            r0 = prior[iid]
            files = list(r0["s1_10"]) + list(r0["extra"])
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            snapshot = w.snapshot_id
            row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                               (snapshot,)).fetchone()
            repo = Repository(conn, snapshot, row[0], row[1])
            print("=" * 78)
            print(f"{iid}  ({len(files)} files)")
            print("=" * 78)
            for i, path in enumerate(files, 1):
                tag = "S1" if i <= 10 else "S2"
                names = [s.name for s in repo.symbols.values() if s.path == path]
                print(f"[{tag} {i:>2}] {path}   ({len(names)} symbols)")
                print(f"        {', '.join(names[:14])}"
                      + (" ..." if len(names) > 14 else ""))
            w.close()
            del w, repo


if __name__ == "__main__":
    main()
