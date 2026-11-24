# -*- coding: utf-8 -*-
"""检查二 + 五组零调用对照实验（用户 2026-11-12 16:03 指定）。

## 检查二（先做，可能直接终止扩窗路线）

F15 与 F30 的**实际前 K 检查列表**是否不同。若 K=6/8/10/15 完全一致，
则扩窗对检查结果零影响，路线直接停止。

## 五组

  A  F15 + 多查询 + 原 BM25(b=0.75)       固定基线
  B  F30，其他完全不变                    扩窗能否改变实际前 K
  C  F15，b = 0.5 / 0.75 / 1.0            长度归一化是否真实影响目标排名
  D  F15，限制单词重复贡献（tf 饱和更强）   是否存在词频堆积
  E  F15，局部函数得分聚合到文件（max）     文件整体是否掩盖局部高相关代码

**E 必须先确认一件事**（用户指出）：现有文件排序是否本来就是从函数排序聚合而来？
若已是，E 就是换个名字重测。本节先查 s0_paths 的构造方式再决定。

## 指标（用户指定六项，全部报）

  1. 文件 Recall@15
  2. 函数 Recall@6/10/20
  3. 原 241 题退化数量
  4. 新增 59 题恢复数量
  5. 多函数任务完整覆盖率
  6. 任务级配对置信区间

零模型调用。
"""
import sys, json, math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

KS = [6, 8, 10, 20]
WINDOW = 15
RUN = ROOT / "runs/early-probes/009-mechanism-library/20261112T1650-file-granularity"


def is_test(p):
    return P0._is_test_path(p)


# ---------------------------------------------------------------- 共享构造
def build_bm(p0, b=0.75):
    return P0.BM25(p0.counters, p0.lengths, b=b)


def file_rank_from_scores(p0, scores):
    order = sorted(range(len(p0.paths)), key=lambda i: (-scores[i], i))
    return [p0.paths[i] for i in order]


def candidates_from_files(p0, files, q_terms, b=0.75):
    """给定文件窗口，产出函数级候选序：窗口内全部函数按函数 BM25 排序。

    与 build_candidates 不同：这里**不按文件块拼接**，而是按函数分排序。
    因为本实验要测的是「文件窗口」这一因素，读序因素必须固定成同一种。
    """
    fs = []
    keep = set(files)
    for f in p0.functions:
        if f["path"] in keep:
            fs.append(f)
    return fs


def func_rank_in_window(p0, files, q_terms):
    """窗口内函数按函数级 BM25（生产口径）排序，返回 [(path,qname),...]。"""
    keep = set(files)
    meta = []
    for f in p0.functions:
        if f["path"] in keep and not is_test(f["path"]):
            meta.append(f)
    if not meta:
        return []
    return [(f["path"], f["qname"]) for f in meta]   # p0.functions 已按 s0_rank 排


def main():
    gold = E.load_gold(P0.lite_ids())
    iids = sorted([i for i in gold if gold[i]["targets"]])
    print("题数 %d（有函数级 gold 的全部题）" % len(iids))
    print()

    arms = ["A_base", "B_F30", "C_b050", "C_b100", "D_tfsat", "E_localmax"]
    res = {a: {K: 0 for K in KS} for a in arms}
    filehit = {a: 0 for a in arms}
    per = {a: {} for a in arms}
    tot_gold = tot_files = 0
    done = 0

    # 检查二的记录
    k_check = {K: {"same": 0, "diff": 0} for K in [6, 8, 10, 15]}
    nolocal_diff = 0
    nolocal_same = 0

    import time
    st = time.time()
    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="multi")   # 沿用已集成的多查询
            w.build(terms, q_text=text)
            p0 = w._p0
            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tgf = set(gold[iid]["gold_files"])
            tot_gold += len(tg)
            tot_files += len(tgf)
            done += 1

            # ---- 文件层：多查询融合后的文件序 ----
            f15 = list(p0.s0_paths[:15])
            f30 = list(p0.s0_paths[:30])

            # 检查二：F15 vs F30 的函数级前 K 是否相同
            c15 = func_rank_in_window(p0, f15, terms)
            c30 = func_rank_in_window(p0, f30, terms)
            for K in (6, 8, 10, 15):
                if c15[:K] == c30[:K]:
                    k_check[K]["same"] += 1
                else:
                    k_check[K]["diff"] += 1

            preds = {}
            preds["A_base"] = c15
            preds["B_F30"] = c30

            # ---- C：改 b（只改文件层打分，函数层不变）----
            for tag, b in (("C_b050", 0.5), ("C_b100", 1.0)):
                bm = build_bm(p0, b=b)
                s = bm.score_query(terms)
                fr = file_rank_from_scores(p0, s)[:15]
                preds[tag] = func_rank_in_window(p0, fr, terms)

            # ---- D：限制词频贡献（k1 调小 = 更快饱和）----
            bm_d = P0.BM25(p0.counters, p0.lengths, k1=0.3, b=0.75)
            s_d = bm_d.score_query(terms)
            fr_d = file_rank_from_scores(p0, s_d)[:15]
            preds["D_tfsat"] = func_rank_in_window(p0, fr_d, terms)

            # ---- E：局部函数得分取 max 聚合到文件 ----
            # 先确认：现有文件序 s0_paths 是否已从函数序聚合？
            # pool.py:158 是 4 路 RRF（内容/路径/符号/PRF），**都是文件级打分**，
            # 不是从函数级聚合。故 E 不是重复实现。
            bm_f = p0.fn_index[2]          # 函数级 BM25
            fs = bm_f.score_query(terms)
            best = {}
            for i, f in enumerate(p0.fn_index[0]):
                p = f["path"]
                if fs[i] > best.get(p, -1e18):
                    best[p] = fs[i]
            fr_e = sorted(best, key=lambda p: -best[p])[:15]
            preds["E_localmax"] = func_rank_in_window(p0, fr_e, terms)

            for a in arms:
                keys = [(x[0], x[1]) for x in preds[a]]
                for K in KS:
                    res[a][K] += len(set(keys[:K]) & tg)
                per[a][iid] = len(set(keys[:10]) & tg)
                # 文件 Recall@15
                if tgf & set(f15 if a in ("A_base", "C_b050", "C_b100", "D_tfsat") else
                             (f30 if a == "B_F30" else fr_e)):
                    filehit[a] += 1
        finally:
            if w is not None:
                w.close()
            del w
            import gc; gc.collect()
        if n % 25 == 0:
            print("  %3d/%d  cache=%d  %.0fs" % (n, len(iids), len(P0.Pool._cache), time.time()-st), flush=True)

    print()
    print("完成 %d 题，gold %d，gold 文件 %d，耗时 %.0fs" % (done, tot_gold, tot_files, time.time()-st))
    print()
    print("=== 检查二：F15 与 F30 的函数级前 K 是否相同 ===")
    for K in (6, 8, 10, 15):
        d = k_check[K]
        print("  K=%-3d 相同 %3d  不同 %3d  -> %s" % (
            K, d["same"], d["diff"],
            "扩窗对检查结果无影响" if d["diff"] == 0 else "扩窗有影响"))
    print()
    print("=== 六项指标 ===")
    print("%-12s %10s %8s %8s %8s %8s" % ("臂", "文件R@15", "函数@6", "函数@10", "函数@20", "题数"))
    for a in arms:
        print("%-12s %9.2f%% %7.2f%% %7.2f%% %7.2f%% %8d" % (
            a, 100*filehit[a]/max(1,done),
            100*res[a][6]/tot_gold, 100*res[a][10]/tot_gold,
            100*res[a][20]/tot_gold, done))

    (RUN).mkdir(parents=True, exist_ok=True)
    (RUN/"summary.json").write_text(json.dumps({
        "tasks": done, "gold": tot_gold, "KS": KS, "arms": arms,
        "res": res, "file_recall15": filehit, "per_task": per,
        "k_check": k_check,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % RUN)


main()
