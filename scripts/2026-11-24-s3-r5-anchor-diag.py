"""120 诊断（全 299 题）：R5 理由里的标识符在各过滤环节剩多少。

逐环节计数，用于解释 B 臂为什么在候选层没有带来目标变化。

用法：
  python scripts/2026-11-24-s3-r5-anchor-diag.py --all
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sqlite3
import sys
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
R5_REQ = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/requests.jsonl"
OUT = ROOT / "runs/s3-function-locator/120-r5-anchor/20261124-anchors"
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    return row[0], row[1]


def func_idents(node):
    out = set()
    a = node.args
    for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
        out.add(arg.arg)
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            out.add(child.id)
        elif isinstance(child, ast.Attribute):
            out.add(child.attr)
    return out


def load_r5():
    out = {}
    for line in R5_REQ.open(encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("status") != "ok":
            continue
        try:
            payload = json.loads(r["text"])
        except (json.JSONDecodeError, KeyError):
            continue
        out[r["iid"]] = [(f["path"], f.get("reason") or "")
                         for f in (payload.get("files") or [])
                         if isinstance(f, dict) and f.get("path")]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    r5 = load_r5()
    iids = sorted(prior)
    if args.limit:
        iids = iids[: args.limit]

    tot = Counter()
    per_task = []
    with sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            r0 = prior[iid]
            files = list(r0["s1_10"]) + list(r0["extra"])
            window = set(files)
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            snap = w.snapshot_id
            repo = Repository(conn, snap, *identity(conn, snap))
            w.close()

            file_sets = {}
            for path in files:
                src = repo.source.get(path)
                if src is None:
                    continue
                try:
                    tree = ast.parse(src)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        file_sets.setdefault(path, []).append(func_idents(node))
            del repo

            st = Counter()
            issue_lower = text.lower()
            for path, reason in r5.get(iid, []):
                if not reason:
                    continue
                idents = {m.group(0) for m in IDENT.finditer(reason)}
                st["raw"] += len(idents)
                if path not in window:
                    st["file_outside_window"] += len(idents)
                    continue
                st["file_in_window"] += len(idents)
                sets = file_sets.get(path) or []
                for sym in idents:
                    if sym.lower() in issue_lower:
                        st["in_issue"] += 1
                        continue
                    st["not_in_issue"] += 1
                    holders = sum(1 for s in sets if sym in s)
                    if holders == 0:
                        st["no_holder"] += 1
                    elif holders == 1:
                        st["unique"] += 1
                    else:
                        st["multi_holder"] += 1
            tot.update(st)
            per_task.append({"iid": iid, **dict(st)})
            memguard.check(2400, iid)
            if n == 1 or n % 50 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} rss={memguard.rss_mb():.0f}MiB", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "r5_symbol_funnel.json").write_bytes(
        (json.dumps({"totals": dict(tot), "per_task": per_task},
                    indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    print()
    for k in ("raw", "file_outside_window", "file_in_window", "in_issue",
              "not_in_issue", "no_holder", "unique", "multi_holder"):
        print(f"  {k:<22} {tot.get(k, 0)}")
    print()
    print(f"  有唯一绑定符号的题   {sum(1 for t in per_task if t.get('unique', 0) > 0)}"
          f" / {len(per_task)}")


if __name__ == "__main__":
    main()
