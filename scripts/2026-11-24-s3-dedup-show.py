"""把 115 的读数落到一道具体题上，便于核对口径。

给一个 iid，打印：候选函数总数、前 20 位函数与名次、gold 的位置、
被判定为纯转发的函数及其名次、被下沉的函数及其名次。

用法：
  python scripts/2026-11-24-s3-dedup-show.py --iid django__django-14155
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import pool as P0
import p1_access as P1
from curaloc import Repository

spec = importlib.util.spec_from_file_location(
    "d115", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

eval_spec = importlib.util.spec_from_file_location(
    "eval115", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iid", required=True)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args()
    warnings.filterwarnings("ignore")

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in D.SOURCE.open(encoding="utf-8") if l.strip()}
    r0 = prior[args.iid]
    files = list(r0["s1_10"]) + list(r0["extra"])
    gold = E.load_gold(P0.lite_ids())
    targets = {tuple(t) for t in (gold[args.iid].get("targets") or [])}

    w = P1.P1World(args.iid, query_mode="single")
    terms, text = P0.issue_terms(args.iid)
    w.build(terms, q_text=text)
    allf = w.all_functions()
    snapshot = w.snapshot_id
    base = D.order_global(allf, files)

    with P0.sqlite3.connect(P0.DB, uri=True) as conn:
        repo = Repository(conn, snapshot, *D.identity(conn, snapshot))
        nodes = D.symbol_nodes(repo, files)
        deduped, stats = D.dedup(base, nodes)
        del repo
    w.close()
    del w
    gc.collect()

    print(f"iid {args.iid}")
    print(f"候选文件 {len(files)} 个：s1_10 {len(r0['s1_10'])} ＋ extra {len(r0['extra'])}")
    print(f"候选函数 {len(base)} 个；gold 函数 {len(targets)} 个")
    for p, q in sorted(targets):
        pos = next((i + 1 for i, f in enumerate(base)
                    if f["path"] == p and f["qname"] == q), None)
        print(f"  gold: {p}::{q}  名次 {pos}")

    print(f"\n--- 原序前 {args.top} 位 ---")
    for i, f in enumerate(base[:args.top], 1):
        mark = " ← gold" if (f["path"], f["qname"]) in targets else ""
        print(f"  {i:3d}. {f['path']}::{f['qname']}{mark}")

    print(f"\n--- 纯转发函数（共 {stats['pure_forwarders']} 个）---")
    for i, f in enumerate(base):
        node = nodes.get((f["path"], f["start"]))
        if node is None:
            continue
        ok, key, why = D.forward_probe(node)
        if ok:
            print(f"  名次 {i+1:5d}  {f['path']}::{f['qname']}  出处 {key[0]}{key[1]}")

    print(f"\n--- 被下沉（共 {stats['demoted']} 个）---")
    pos = {(f["path"], f["qname"]): i + 1 for i, f in enumerate(base)}
    for g in stats["groups_fired"]:
        print(f"  组 出处={g['key']}{tuple(g['args'])}")
        for p, q in g["members"]:
            tag = "保留" if (p, q) == tuple(g["kept"]) else "下沉"
            print(f"    [{tag}] 名次 {pos.get((p,q)):5d}  {p}::{q}")

    print(f"\n--- 去重后前 {args.top} 位 ---")
    for i, f in enumerate(deduped[:args.top], 1):
        mark = " ← gold" if (f["path"], f["qname"]) in targets else ""
        print(f"  {i:3d}. {f['path']}::{f['qname']}{mark}")
    print(f"\n原序前 10 与去重后前 10 是否同一集合："
          f"{[(f['path'],f['qname']) for f in base[:10]] == [(f['path'],f['qname']) for f in deduped[:10]]}")


if __name__ == "__main__":
    main()
