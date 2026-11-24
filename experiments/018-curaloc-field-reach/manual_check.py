"""018 人工核对：把被接受的字段推断逐条回读真实源码，确认「类型证据」不是实现幻觉。

只用于 Q1 抽样核对，不参与判据、不进入主读数。
"""
from __future__ import annotations

import argparse
import ast
import json
import sqlite3
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/018-curaloc-field-reach"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

import prereq
from curaloc import Repository
from src.config.paths import PATHS


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    samples = list(rows(ROOT / "runs/s0-preprocess/018-curaloc-field-reach" / args.run_id / "samples.jsonl"))
    if not samples:
        raise SystemExit("No accepted samples to check")
    wanted = {s["iid"] for s in samples}
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in wanted}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in wanted}

    out = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for iid in sorted(wanted):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                view = prereq.Analysis(repo)
                for sample in [s for s in samples if s["iid"] == iid]:
                    caller = next((sid for sid, sym in repo.symbols.items()
                                   if sym.name == sample["caller"]
                                   and sym.path == sample["path"]), None)
                    if caller is None:
                        out.append({**sample, "check": "caller not found"})
                        continue
                    cls = repo.symbols[caller].owner
                    lines = repo.source[sample["path"]].splitlines()
                    # 沿类链把该字段的每一处赋值原文列出来
                    evidence, seen, pending = [], set(), deque([cls])
                    while pending:
                        current = pending.popleft()
                        if current in seen or current is None:
                            continue
                        seen.add(current)
                        local = view.field_entries(current)
                        if sample["field"] in local:
                            evidence = [list(x) for x in local[sample["field"]]]
                            for sub in ast.walk(view.fnodes[(repo.symbols[current].path,
                                                             repo.symbols[current].start)]):
                                pass
                            break
                        pending.extend(sorted(repo.bases[current]))
                    out.append({
                        **sample,
                        "caller_class": repo.symbols[cls].name if cls else None,
                        "evidence": evidence,
                        "target_owner": repo.symbols[sample["target_sid"]].owner
                        and repo.symbols[repo.symbols[sample["target_sid"]].owner].name,
                        "check": "ok",
                    })
            finally:
                del repo

    path = ROOT / "runs/s0-preprocess/018-curaloc-field-reach" / args.run_id / "manual_check.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in out:
        print(json.dumps({k: row[k] for k in ("iid", "caller", "call", "field", "status",
                                              "evidence", "target", "target_owner")},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
