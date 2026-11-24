"""118 第 3 步：三个同预算排序臂（零模型调用）。

全部复用原 299 题、逐题 15 个文件、10 个输出名额。**每题只建一次快照**，逐题落盘。

  A · 文本基线   116 control（order_global），应复现 153/372，逐题核对
  B · 路径对照   优先提名 issue 点名的失败入口；若它已在前 10，从同一路径文件里
                 选文本排名最高的窗内候选
  C · 参数核对   提名首次丢弃或改写该选项的函数

替换规则（冻结）：仅当 C 找到唯一落地函数、且它在 A 的前 10 之外时，B、C 各换掉 A 的
第 10 名；B 也只从前 10 之外选。其余题三臂原样输出。两臂换位次数因此完全相同。

用法：
  python scripts/2026-11-24-s3-equivalent-entry-arms.py
  python scripts/2026-11-24-s3-equivalent-entry-arms.py --limit 5 --outdir scratch/p118
"""
from __future__ import annotations

import argparse
import gc
import json
import random
import sqlite3
import sys
import time
import warnings
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import importlib.util  # noqa: E402

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval118", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
TRACE = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-trace/trace.json"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-arms"
KS = (6, 8, 10, 20)
K10 = "10"

# B 优先提名的「issue 点名的失败入口」（第 1 步标注）
B_TARGET = {
    "matplotlib__matplotlib-26011": ("lib/matplotlib/axes/_base.py", "Axes.set_xlim"),
    "sphinx-doc__sphinx-8713": ("sphinx/ext/napoleon/docstring.py",
                                "GoogleDocstring._parse_other_parameters_section"),
    "django__django-14667": ("django/db/models/query.py", "QuerySet.defer"),
    "django__django-12453": ("django/db/backends/base/creation.py",
                             "BaseDatabaseCreation.deserialize_db_from_string"),
}


def order_window(allf, files):
    fset = set(files)
    out = [f for f in allf if f["path"] in fset and not P0._is_test_path(f["path"])]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--iids", help="逗号分隔，只跑这些题")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    trace = {r["iid"]: r for r in json.loads(TRACE.read_text(encoding="utf-8"))}
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())

    outdir = Path(args.outdir) if args.outdir else OUT_DEFAULT
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [i for i in iids if i in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                base = order_window(w.all_functions(), files)

                keys = [(f["path"], f["qname"]) for f in base]
                rank = {k: i + 1 for i, k in enumerate(keys)}
                # 存前 20 个，K=20 才不会被截到 10
                a_keys = keys[:max(KS)]

                t = trace.get(iid)
                located = bool(t) and t["settle"].get("status") == "located"
                row = {"iid": iid, "n_gold": len(targets), "n_window": len(keys),
                       "applicable": located}
                b_keys, c_keys = list(a_keys), list(a_keys)

                if located:
                    c_key = (t["settle"]["path"], t["settle"]["qname"])
                    row["c_target"] = list(c_key)
                    row["c_rank"] = rank.get(c_key)
                    row["c_in_window"] = c_key in rank
                    if row["c_in_window"] and row["c_rank"] > 10:
                        btk = B_TARGET.get(iid)
                        b_key = btk if (btk and btk in rank and rank[btk] > 10) else None
                        row["b_target"] = list(btk) if btk else None
                        row["b_target_rank"] = rank.get(btk) if btk else None
                        if b_key is None:
                            path = btk[0] if btk else c_key[0]
                            for k in keys:
                                if k[0] == path and rank[k] > 10:
                                    b_key = k
                                    break
                        if b_key is not None:
                            row["swap"] = True
                            row["b_pick"] = list(b_key)
                            row["b_pick_rank"] = rank[b_key]
                            b_keys[9] = b_key
                            c_keys[9] = c_key


                row["keys"] = {"a": [list(k) for k in a_keys],
                               "b": [list(k) for k in b_keys],
                               "c": [list(k) for k in c_keys]}
                row["hits"] = {
                    arm: {str(k): len(set([tuple(x) for x in row["keys"][arm]][:k])
                                      & targets) for k in KS}
                    for arm in ("a", "b", "c")}
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 25 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    print(f"done {outdir} errors={errors}")
    analyse(outdir)


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    denom = sum(r["n_gold"] for r in rows)
    out = {"tasks": len(rows), "gold": denom, "cells": {}}
    for arm in ("a", "b", "c"):
        hits = {str(k): sum(r["hits"][arm][str(k)] for r in rows) for k in KS}
        out["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, denom), 4) for k, v in hits.items()},
            "tasks_any": {str(k): sum(1 for r in rows if r["hits"][arm][str(k)] > 0)
                          for k in KS}}
    rng = random.Random(20261124)
    for name, x, y in (("C_vs_B", "c", "b"), ("C_vs_A", "c", "a"), ("B_vs_A", "b", "a")):
        d = [r["hits"][x][K10] - r["hits"][y][K10] for r in rows]
        up = sum(1 for v in d if v > 0)
        dn = sum(1 for v in d if v < 0)
        boot = sorted(sum(d[rng.randrange(len(d))] for _ in d) for _ in range(2000))
        out[name] = {"up": up, "down": dn, "same": len(d) - up - dn,
                     "delta": sum(d), "p": round(exact_p(up, dn), 6),
                     "ci95": [boot[50], boot[1949]]}
    app = [r for r in rows if r.get("swap")]
    out["applicable"] = {
        "screened_in": sum(1 for r in rows if r["applicable"]),
        "swapped": len(app),
        "c_gained": sum(1 for r in app if r["hits"]["c"][K10] > r["hits"]["a"][K10]),
        "c_lost": sum(1 for r in app if r["hits"]["c"][K10] < r["hits"]["a"][K10]),
        "b_gained": sum(1 for r in app if r["hits"]["b"][K10] > r["hits"]["a"][K10]),
        "b_lost": sum(1 for r in app if r["hits"]["b"][K10] < r["hits"]["a"][K10]),
        "detail": [{"iid": r["iid"], "c_rank": r["c_rank"],
                    "b_pick": r.get("b_pick"), "b_pick_rank": r.get("b_pick_rank"),
                    "a": r["hits"]["a"][K10], "b": r["hits"]["b"][K10],
                    "c": r["hits"]["c"][K10]} for r in app],
    }
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
