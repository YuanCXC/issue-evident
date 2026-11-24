# -*- coding: utf-8 -*-
"""2×2 因子实验：多查询（窗口集合） × 读序（名额分布）是两个正交因素吗？

## 为什么必须做这个

§4.22 已证：现状读序是「文件块拼接」，62.5% 的题把 20 个读名额全花在一个文件里。
§4.28 已证：多查询改变 allf 序 → 窗口文件集合 30/30 全变，gold 文件覆盖 70%→83.3%。

这是两个不同层面的改进：
  · 多查询改的是「窗口里有哪些文件」（文件层集合）
  · 读序修复改的是「读名额怎么在窗口内分布」（函数层顺序）

若二者正交，组合应显著优于各自单独；若重叠，组合同样好但单独都不够。

## 四臂

  A  single + block   现状（§4.22 实测 K=20 仅 30.6%）
  B  multi  + block   只有多查询（= 当前已集成的生产状态）
  C  single + rank    只有读序修复（§4.22.4 方向）
  D  multi  + rank    两者组合

  block = 文件块拼接（build_candidates 现状：一个文件读完再读下一个）
  rank  = 窗口内全部函数按 s0_rank 排 + 剔测试实体（§4.22.4）

## 口径

  · 零模型调用，只测「按该序取前 K 个」的 gold 捕获
  · gold 用 S1 主口径，372 个函数（294 题）
  · 窗口 = allf 首次出现的前 CAND_F_FILES=15 个文件（与生产完全一致，
    直接调 M8.build_candidates 取，不自己重写）

## 判据（运行前写死）

  F-1  多查询独立有效：B − A @K=10 > 0 且 McNemar p < 0.05
  F-2  读序独立有效：C − A @K=10 > 0 且 McNemar p < 0.05
  F-3  正交（可加）：D − max(B,C) 显著为正
       -> 若 D 不显著优于 max(B,C)，则两者重叠，只能取其一
  F-4  D − A 应显著为正（组合总收益）

用法：python scripts/2026-11-12-m8-stage-combination.py [--max-tasks N]
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import m8_constraint_adaptive as M8

KS = [6, 8, 10, 20]
ARMS = ["A_single_block", "B_multi_block", "C_single_rank", "D_multi_rank"]
ARM_ALIAS = {("single", "block"): "A_single_block", ("multi", "block"): "B_multi_block",
             ("single", "rank"): "C_single_rank", ("multi", "rank"): "D_multi_rank"}
OUTDIR = ROOT / "runs/early-probes/009-mechanism-library/20261112T1500-stage-combination"


def order_block(world, files):
    """文件块拼接：一个文件的全部函数读完，再读下一个文件。= build_candidates 现状。"""
    out = []
    for p in files:
        out.extend(world.by_file(p))
    return out


def order_rank(world, files):
    """窗口内全部函数按 s0_rank 排，并剔除测试实体。= §4.22.4 的修复方向。"""
    fs = []
    for p in files:
        fs.extend(world.by_file(p))
    fs = [f for f in fs if not P0._is_test_path(f["path"])]
    return sorted(fs, key=lambda f: f["s0_rank"])


def mcnemar(a, b):
    """以 b 为新方法。返回 (b 赢, b 输, 平, p)。"""
    w = l = t = 0
    for x, y in zip(a, b):
        if y > x:
            w += 1
        elif y < x:
            l += 1
        else:
            t += 1
    n = w + l
    if n == 0:
        return w, l, t, 1.0
    p = sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2
    return w, l, t, min(1.0, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-tasks", type=int, default=0)
    ap.add_argument("--outdir", default=str(OUTDIR))
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted([i for i in gold if gold[i]["targets"]])
    if args.max_tasks:
        iids = iids[:args.max_tasks]

    print("题数 %d" % len(iids))
    print("四臂：single/multi × block/rank（2x2 因子，零模型调用）")
    print()

    res = {a: {K: 0 for K in KS} for a in ARMS}
    per = {a: {} for a in ARMS}
    nfiles = []
    ntest_first = 0
    tot = done = 0
    t0 = time.time()

    for n, iid in enumerate(iids, 1):
        w1 = w2 = None
        try:
            terms, text = P0.issue_terms(iid)
            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tot += len(tg)
            done += 1

            for mode in ("single", "multi"):
                w = P1.P1World(iid, query_mode=mode)
                w.build(terms, q_text=text)
                M = M8.M8A2()
                files, _seeds, _allf = M.build_candidates(w)
                nfiles.append(len(files))
                if files and P0._is_test_path(files[0]):
                    ntest_first += 1
                for ordname, order in (("block", order_block(w, files)),
                                       ("rank", order_rank(w, files))):
                    key = ARM_ALIAS[(mode, ordname)]
                    keys = [(f["path"], f["qname"]) for f in order]
                    for K in KS:
                        res[key][K] += len(set(keys[:K]) & tg)
                    per[key][iid] = len(set(keys[:10]) & tg)
                if mode == "single":
                    w1 = w
                else:
                    w2 = w
        finally:
            for w in (w1, w2):
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
            del w1, w2
            gc.collect()

        if n % 25 == 0:
            print("  %3d/%d  Pool._cache=%d  %.0fs" % (
                n, len(iids), len(P0.Pool._cache), time.time() - t0), flush=True)

    print()
    print("完成 %d 题，gold %d，耗时 %.0fs" % (done, tot, time.time() - t0))
    print("窗口文件数中位 %d；第 1 个窗口文件是测试文件的题 %d/%d" % (
        sorted(nfiles)[len(nfiles)//2], ntest_first, 2*done))
    print()
    print("%-18s %8s %8s %8s %8s" % ("臂", "K=6", "K=8", "K=10", "K=20"))
    for a in ARMS:
        print("%-18s %7.2f%% %7.2f%% %7.2f%% %7.2f%%" % (a,
              100*res[a][6]/tot, 100*res[a][8]/tot,
              100*res[a][10]/tot, 100*res[a][20]/tot))

    keys = sorted(per["A_single_block"])
    def mc(a, b):
        return mcnemar([per[a][i] for i in keys], [per[b][i] for i in keys])

    print()
    print("=== 判据 @K=10 ===")
    w_, l_, t_, p_ = mc("A_single_block", "B_multi_block")
    d = 100*(res["B_multi_block"][10]-res["A_single_block"][10])/tot
    print("  F-1 多查询独立有效    B-A %+6.2fpp  赢%3d 输%3d 平%3d p=%.4f -> %s" % (
        d, w_, l_, t_, p_, "PASS" if (d > 0 and p_ < 0.05) else "FAIL"))
    w_, l_, t_, p_ = mc("A_single_block", "C_single_rank")
    d = 100*(res["C_single_rank"][10]-res["A_single_block"][10])/tot
    print("  F-2 读序独立有效      C-A %+6.2fpp  赢%3d 输%3d 平%3d p=%.4f -> %s" % (
        d, w_, l_, t_, p_, "PASS" if (d > 0 and p_ < 0.05) else "FAIL"))

    best_of_two = "B_multi_block" if res["B_multi_block"][10] >= res["C_single_rank"][10] else "C_single_rank"
    w_, l_, t_, p_ = mc(best_of_two, "D_multi_rank")
    d = 100*(res["D_multi_rank"][10]-res[best_of_two][10])/tot
    print("  F-3 正交（可加）      D-%s %+6.2fpp  赢%3d 输%3d 平%3d p=%.4f -> %s" % (
        best_of_two[0], d, w_, l_, t_, p_, "PASS" if (d > 0 and p_ < 0.05) else "FAIL"))
    w_, l_, t_, p_ = mc("A_single_block", "D_multi_rank")
    d = 100*(res["D_multi_rank"][10]-res["A_single_block"][10])/tot
    print("  F-4 组合总收益        D-A %+6.2fpp  赢%3d 输%3d 平%3d p=%.4f -> %s" % (
        d, w_, l_, t_, p_, "PASS" if (d > 0 and p_ < 0.05) else "FAIL"))

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot, "KS": KS, "arms": ARMS,
        "res": res, "per_task_at10": per,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()
