# -*- coding: utf-8 -*-
"""候选构造 2x2 因子基线：K=6/8/10/20 四格全表，零模型调用。

## 为什么单独做这一个脚本

架构重写需要一个**逐位可复现的回归锚点**。此前这四格散在两个脚本里：

  P0 / P1n / P1 / P2   -> scripts/2026-11-12-m8-check-strategies.py
  块序 + 剔测试         -> scripts/2026-11-12-m8-window-arms.py (A_block_order)

两个脚本各自的 K 集合、窗口取法、失败处理不完全相同，横着拼容易拼错
口径。本脚本用**一次建池**同时产出四格，保证：

  1. 同一题、同一 allf、同一目标集，四格只差 (排序, 剔测试) 两个布尔开关；
  2. 四格共用同一份 W2 窗口文件集，不各算一次；
  3. 每格的逐题命中同时落盘，McNemar 可复核。

## 四格定义（与既有读数逐字对齐）

  A  block  + 不剔测试   = 生产历史读序（build_candidates 现状）
  B  block  + 剔测试
  C  global + 不剔测试
  D  global + 剔测试     = P1（本项目认定的读序修复）

  block  : 按窗口文件顺序成块，文件内按 (s0_rank, qname)
  global : 窗口内全部函数按 (s0_rank, path, qname) 统一排序
  剔测试 : pool._is_test_path(path) 为真则剔除（复用唯一实现，不另写）

## 已知对应关系（用于交叉核对，不是本脚本的目标）

  A = check-strategies P0           B = window-arms A_block_order
  C = check-strategies P1n          D = check-strategies P1

## 输出

  <outdir>/rows.jsonl    逐题四格命中（K=6/8/10/20）
  <outdir>/summary.json  汇总 + 分解 + McNemar

用法：
  python scripts/2026-11-13-locator-2x2-baseline.py
  python scripts/2026-11-13-locator-2x2-baseline.py --limit 20 --outdir scratch/smoke
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import memguard
import pool as P0
import p1_access as P1

WINDOW = 15
KS = (6, 8, 10, 20)
CELLS = ("A_block_noexcl", "B_block_excl", "C_global_noexcl", "D_global_excl")
LOGEVERY = 25


def window_files(allf, k=WINDOW):
    """W2：全仓函数序里首次出现的 k 个文件（生产 build_candidates 口径）。"""
    files, seen = [], set()
    for f in allf:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= k:
            break
    return files


def order_block(allf, files, drop_test):
    """文件块拼接序：按文件顺序，文件内 (s0_rank, qname)。"""
    by_path = {}
    for f in allf:
        if drop_test and P0._is_test_path(f["path"]):
            continue
        by_path.setdefault(f["path"], []).append(f)
    out = []
    for p in files:
        fs = by_path.get(p) or []
        fs.sort(key=lambda f: (f["s0_rank"], f["qname"]))
        out.extend(fs)
    return out


def order_global(allf, files, drop_test):
    """全局函数序：窗口内全部函数按 (s0_rank, path, qname) 统一排序。"""
    fset = set(files)
    out = [f for f in allf
           if f["path"] in fset and not (drop_test and P0._is_test_path(f["path"]))]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def exact_binom_two_sided(k, n, p=0.5):
    """精确二项检验（双侧），不引入 scipy。与 check-strategies 同一实现。"""
    if n <= 0:
        return None

    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))

    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def mcnemar(task_x, task_y, k):
    """任务级配对：只统计「该 K 上是否命中至少一个 gold」的 0/1 差。"""
    a_only = b_only = 0
    for iid in task_x:
        hx = 1 if task_x[iid].get(k, 0) else 0
        hy = 1 if task_y[iid].get(k, 0) else 0
        if hx and not hy:
            a_only += 1
        elif hy and not hx:
            b_only += 1
    n = a_only + b_only
    return {"a_only": a_only, "b_only": b_only, "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(a_only, n), 4) if n else None}


def run(args):
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        (datetime.now().strftime("%Y%m%dT%H%M") + "-locator-2x2"))
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"

    done = set()
    if args.resume and rows_path.exists():
        with rows_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["iid"])
                except Exception:
                    pass
        print("断点续跑：已完成 %d 题" % len(done))

    print("题数 %d   WINDOW=%d   KS=%s" % (len(iids), WINDOW, list(KS)))
    print("输出 %s" % outdir)
    print("=" * 88)

    t0 = time.time()
    n_ok = 0
    fh = rows_path.open("a", encoding="utf-8")
    try:
        for n, iid in enumerate(iids, 1):
            if iid in done:
                continue
            w = None
            try:
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                files = window_files(allf)
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}

                orders = {
                    "A_block_noexcl": order_block(allf, files, False),
                    "B_block_excl": order_block(allf, files, True),
                    "C_global_noexcl": order_global(allf, files, False),
                    "D_global_excl": order_global(allf, files, True),
                }
                row = {"iid": iid, "n_gold": len(targets),
                       "n_files": len(files),
                       "first_file_is_test": bool(files) and P0._is_test_path(files[0]),
                       "cells": {}}
                for cname, order in orders.items():
                    keys = [(f["path"], f["qname"]) for f in order]
                    row["cells"][cname] = {
                        "n_cand": len(keys),
                        "n_test_cand": sum(1 for f in order if P0._is_test_path(f["path"])),
                        "hits": {k: len(set(keys[:k]) & targets) for k in KS},
                    }
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                n_ok += 1
            except Exception as exc:
                import traceback
                traceback.print_exc()
                print("  [error] %s: %s" % (iid, exc))
            finally:
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
                del w
                gc.collect()

            if n % LOGEVERY == 0:
                cur = memguard.check(note="2x2 基线")
                print("  %3d/%d  RSS=%.0fMB  Pool._cache=%d  %.0fs"
                      % (n, len(iids), cur, len(P0.Pool._cache), time.time() - t0),
                      flush=True)
    finally:
        fh.close()

    # ---------------- 汇总 ----------------
    # **必须按 iid 去重**：断点续跑时同一题可能被写多次（先被杀掉的进程已经写过
    # 一行，续跑又写一行）。不去重会让 n_tasks 与 gold_total 一起虚高——
    # 第一次跑出 311 题 / 385 gold（真值是 300 / 372），所有比率都算错。
    # 这一类错误逐位复核发现不了，只有对 gold_total 才看得见。
    rows_by_iid, n_lines = {}, 0
    with rows_path.open(encoding="utf-8") as f:
        for line in f:
            n_lines += 1
            try:
                r = json.loads(line)
            except Exception:
                continue
            if "iid" in r:
                rows_by_iid[r["iid"]] = r      # 后写覆盖先写
    rows = list(rows_by_iid.values())
    if n_lines != len(rows):
        print("!! rows.jsonl 有 %d 行重复，已按 iid 去重为 %d 题"
              % (n_lines - len(rows), len(rows)))

    tot_gold = sum(r["n_gold"] for r in rows)
    summary = {
        "meta": {
            "n_tasks": len(rows),
            "window": WINDOW,
            "ks": list(KS),
            "wall_s": round(time.time() - t0, 1),
            "cells": {
                "A_block_noexcl": "块序 + 不剔测试（生产历史读序）",
                "B_block_excl": "块序 + 剔测试",
                "C_global_noexcl": "全局序 + 不剔测试",
                "D_global_excl": "全局序 + 剔测试（P1，读序修复）",
            },
            "note": "四格共用同一 W2 窗口与同一 allf，只差 (排序, 剔测试) 两个布尔开关",
        },
        "gold_total": tot_gold,
        "first_file_is_test": "%d/%d" % (sum(1 for r in rows if r["first_file_is_test"]), len(rows)),
        "cells": {},
    }
    for cname in CELLS:
        hits = {k: sum(r["cells"][cname]["hits"][str(k)] for r in rows) for k in KS}
        summary["cells"][cname] = {
            "hits": {("K%d" % k): hits[k] for k in KS},
            "rate": {("K%d" % k): round(hits[k] / tot_gold, 4) for k in KS},
            "n_cand_mean": round(sum(r["cells"][cname]["n_cand"] for r in rows) / len(rows), 1),
            "n_test_cand_mean": round(
                sum(r["cells"][cname]["n_test_cand"] for r in rows) / len(rows), 1),
        }

    # 分解：两条链都报（交互项 = 两链之和之差）
    dec = {}
    for k in KS:
        a = summary["cells"]["A_block_noexcl"]["hits"]["K%d" % k]
        b = summary["cells"]["B_block_excl"]["hits"]["K%d" % k]
        c = summary["cells"]["C_global_noexcl"]["hits"]["K%d" % k]
        d = summary["cells"]["D_global_excl"]["hits"]["K%d" % k]
        dec["K%d" % k] = {
            "chain1_test_then_order": {"drop_test": b - a, "then_order": d - b,
                                       "total": d - a},
            "chain2_order_then_test": {"order": c - a, "then_drop_test": d - c,
                                       "total": d - a},
            "interaction": (b - a + d - b) - (c - a + d - c),
            "pp": {"drop_test": round(100 * (b - a) / tot_gold, 2),
                   "order": round(100 * (c - a) / tot_gold, 2),
                   "total": round(100 * (d - a) / tot_gold, 2)},
        }
    summary["decomposition"] = dec

    tx = {r["iid"]: {k: r["cells"]["A_block_noexcl"]["hits"][str(k)] for k in KS} for r in rows}
    ty = {r["iid"]: {k: r["cells"]["D_global_excl"]["hits"][str(k)] for k in KS} for r in rows}
    summary["mcnemar_A_vs_D"] = {("K%d" % k): mcnemar(tx, ty, k) for k in KS}

    with (outdir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)

    # ---------------- 打印 ----------------
    print()
    print("完成 %d 题，gold %d，耗时 %.0fs" % (len(rows), tot_gold, time.time() - t0))
    print("首个窗口文件是测试文件的题：%s" % summary["first_file_is_test"])
    print()
    print("%-18s %10s %10s %10s %10s" % ("格", "K=6", "K=8", "K=10", "K=20"))
    for cname in CELLS:
        c = summary["cells"][cname]
        print("%-18s " % cname + " ".join(
            "%5d/%3.1f%%" % (c["hits"]["K%d" % k], 100 * c["rate"]["K%d" % k]) for k in KS))
    print()
    print("候选规模（均值）：" + "  ".join(
        "%s=%.1f(测试%.1f)" % (c, summary["cells"][c]["n_cand_mean"],
                               summary["cells"][c]["n_test_cand_mean"]) for c in CELLS))
    print()
    print("%-6s %12s %12s %12s" % ("K", "剔测试(gold)", "排序(gold)", "合计(gold)"))
    for k in KS:
        p = dec["K%d" % k]["pp"]
        print("%-6s %+8.2fpp %+8.2fpp %+8.2fpp" % ("K=%d" % k, p["drop_test"], p["order"], p["total"]))
    print()
    print("McNemar A(块序不剔) vs D(全局剔) 任务级：")
    for k in KS:
        m = summary["mcnemar_A_vs_D"]["K%d" % k]
        print("  K=%-3d 只A=%3d 只D=%3d n=%3d p=%s" % (
            k, m["a_only"], m["b_only"], m["n_discordant"], m["p_two_sided"]))
    print()
    print("summary -> %s" % (outdir / "summary.json"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    memguard.watch()
    run(args)


if __name__ == "__main__":
    main()
