"""零调用准备 v2：用真实 P1World 建精确候选集，算公平基线、信息量成本与 oracle 上界。

为什么要重做
------------
v1（20261113T1240-llm-funcprep）跑在 pool_cache 上，而缓存只存**全仓前 200 个函数**，
于是「窗口内函数」被截断（真实中位 197，缓存内中位 40）。据此定下的 NFILE / token
估算与 fair baseline 全部失真。本脚本每题重建 P1World，不依赖缓存。

本脚本**零模型调用**，只回答四件事
----------------------------------
Q1 公平题集：gold 落在前 NFILE 个文件内的题共有多少？gold 共多少？
   （不是「BM25 前 10 没命中」的题——那个题集会让基线结构性为 0）
Q2 公平基线：在同一候选集上，BM25 序的 R@1/3/5/10 是多少？
Q3 信息量成本：给每个候选加一行行为描述，prompt 会涨多少 token？
Q4 oracle 上界：若模型在候选集内完美挑选，R@k 上限是多少？

产物
----
scratch/prep_v2/ 下逐题 jsonl + summary.json。**scratch 会被清空**，留档结论写进活文档。
"""
from __future__ import annotations

import gc
import json
import statistics as st
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import funcdesc as FD
import p1_access as P1
import pool as P0

NFILE_LIST = (2, 3, 5)
K_LIST = (1, 3, 5, 10)
OUT = ROOT / "scratch/prep_v2"

RSS_LIMIT_MB = 6000
"""内存硬上限。超过即**主动退出**并把已完成部分留在 rows.jsonl（逐题落盘，可续跑）。

2026-11-13 事故：第一版漏了 w.close()，跑到 260/294 时 RSS 19.5 GB，
把整机内存吃满，用户报「你把内存弄炸了」。教训不是「记得关」，而是
**必须有独立于人工记忆的硬闸门**——否则同类泄漏下次还会悄悄发生。"""


def _rss_mb():
    """当前进程常驻内存（MB）。用于在日志里暴露泄漏，跑挂了也能定位。"""
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return -1.0


def wfiles(funcs, k):
    out, seen = [], set()
    for f in funcs:
        p = f["path"]
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= k:
            break
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(i for i in gold if gold[i]["targets"])
    print("函数级题 %d" % len(iids), flush=True)

    rows = []
    t_start = time.time()
    fout = OUT / "rows.jsonl"

    # 断点续跑：已完成题直接读回，不重建池
    done = {}
    if fout.exists():
        with fout.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    d = json.loads(line)
                    done[d["iid"]] = d
        print("断点续跑：已有 %d 题" % len(done), flush=True)

    for ti, iid in enumerate(iids, 1):
        if iid in done:
            rows.append(done[iid])
            continue
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid)
        w.build(terms, q_text=text)
        allf = w.all_functions()
        tg = {(a, b) for a, b in gold[iid]["targets"]}
        tgf = set(gold[iid]["gold_files"])

        rec = {"iid": iid, "m": len(tg), "n_func_repo": len(allf),
               "gold_files": sorted(tgf), "by_nfile": {}}

        for F in NFILE_LIST:
            files = wfiles(allf, F)
            s = set(files)
            cand = [f for f in allf
                    if f["path"] in s and not P0._is_test_path(f["path"])]
            cand.sort(key=lambda f: f["s0_rank"])
            pos = {(f["path"], f["qname"]): i for i, f in enumerate(cand, 1)}

            descs = [FD.describe_func(w, c) for c in cand]
            dtok = sum(len(d) // 3 for d in descs)
            ntok = sum(len("%s (%d 行)" % (c["qname"], 1)) // 3 + 2 for c in cand)

            hits = {k: sum(1 for t in tg if pos.get(t, 10 ** 9) <= k)
                    for k in K_LIST}
            gold_in = sum(1 for t in tg if t in pos)
            rec["by_nfile"][F] = {
                "files": files,
                "n_cand": len(cand),
                "n_cand_with_desc": sum(1 for d in descs if d),
                "tok_name_only": ntok,
                "tok_with_desc": dtok,
                "gold_total": len(tg),
                "gold_in_cand": gold_in,
                "bm25_hits": hits,
                "bm25_ranks": {t[0] + "::" + t[1]: pos[t] for t in tg if t in pos},
            }
        # **必须关掉**：P1World.close() 会清 pool.Pool._cache。
        # 该缓存是类级字典，按 snapshot_id 存整个快照的源码与分词；Lite 300 有
        # 297 个唯一快照，不清理会线性累积。2026-11-13 本脚本第一版漏了这一步，
        # 跑到 260/294 时 RSS 涨到 19.5 GB，把机器内存打满——这是缺陷，不是优化。
        w.close()
        del w, allf
        gc.collect()

        # 逐题落盘：中断/崩溃后不必重跑已完成部分
        rows.append(rec)
        with fout.open("a", encoding="utf-8") as fa:
            fa.write(json.dumps(rec, ensure_ascii=False) + "\n")

        # 内存硬闸门：独立于人工记忆，超了立刻停，已完成的部分可续跑
        if _rss_mb() > RSS_LIMIT_MB:
            print("!! RSS %.0f MB 超过上限 %d MB，主动退出（已落盘 %d 题，可续跑）"
                  % (_rss_mb(), RSS_LIMIT_MB, len(rows)), flush=True)
            sys.exit(9)

        if ti % 20 == 0 or ti == len(iids):
            print("  %3d/%d  %.1f 分钟  RSS=%.0f MB  Pool缓存快照=%d"
                  % (ti, len(iids), (time.time() - t_start) / 60,
                     _rss_mb(), len(P0.Pool._cache)), flush=True)

    # ---------------------------------------------------------------- 汇总
    def agg(F):
        sel = [r for r in rows if r["by_nfile"][F]["gold_in_cand"] > 0]
        tg_tot = sum(r["by_nfile"][F]["gold_total"] for r in sel)
        g_in = sum(r["by_nfile"][F]["gold_in_cand"] for r in sel)
        hits = {k: sum(r["by_nfile"][F]["bm25_hits"][k] for r in sel) for k in K_LIST}
        toks_desc = [r["by_nfile"][F]["tok_with_desc"] for r in sel]
        toks_name = [r["by_nfile"][F]["tok_name_only"] for r in sel]
        ncand = [r["by_nfile"][F]["n_cand"] for r in sel]
        return {
            "n_tasks": len(sel), "gold_total": tg_tot, "gold_in_cand": g_in,
            "recall_cand": g_in / max(1, tg_tot),
            "bm25": {k: {"hit": hits[k], "rate": hits[k] / max(1, g_in),
                         "rate_all_gold": hits[k] / max(1, tg_tot)} for k in K_LIST},
            "cand_median": st.median(ncand), "cand_mean": st.mean(ncand),
            "tok_desc_median": st.median(toks_desc), "tok_desc_mean": st.mean(toks_desc),
            "tok_desc_max": max(toks_desc),
            "tok_name_median": st.median(toks_name),
            "desc_overhead_pp": 100.0 * (st.median(toks_desc) / max(1, st.median(toks_name)) - 1),
        }

    summary = {"n_tasks": len(rows), "elapsed_min": (time.time() - t_start) / 60,
               "by_nfile": {F: agg(F) for F in NFILE_LIST}}

    # oracle 上界（候选内完美挑选）
    for F in NFILE_LIST:
        sel = [r for r in rows if r["by_nfile"][F]["gold_in_cand"] > 0]
        tot = sum(r["by_nfile"][F]["gold_total"] for r in sel)
        orc = {}
        for k in K_LIST:
            # 候选内完美挑选：每题最多只能贡献 min(gold_in_cand, k) 个命中
            orc[k] = min(1.0, sum(min(r["by_nfile"][F]["gold_in_cand"], k)
                                  for r in sel) / max(1, tot))
        summary["by_nfile"][F]["oracle_all_gold"] = orc

    print()
    for F in NFILE_LIST:
        a = summary["by_nfile"][F]
        print("=" * 80)
        print("NFILE=%d  题 %d  gold %d（候选内 %d, %.2f%%）"
              % (F, a["n_tasks"], a["gold_total"], a["gold_in_cand"],
                 100 * a["recall_cand"]))
        print("  候选 中位 %d  均值 %.0f" % (a["cand_median"], a["cand_mean"]))
        print("  token 名-only 中位 %d   带描述 中位 %d  均值 %.0f  最大 %d  (+%.0f%%)"
              % (a["tok_name_median"], a["tok_desc_median"], a["tok_desc_mean"],
                 a["tok_desc_max"], a["desc_overhead_pp"]))
        print("  %-6s %10s %10s %10s" % ("K", "hit", "R(in cand)", "R(all gold)"))
        for k in K_LIST:
            b = a["bm25"][str(k)] if str(k) in a["bm25"] else a["bm25"][k]
            print("  %-6d %10d %9.2f%% %9.2f%%"
                  % (k, b["hit"], 100 * b["rate"], 100 * b["rate_all_gold"]))
        o = a["oracle_all_gold"]
        print("  oracle 上界（全 gold 分母）: " +
              "  ".join("R@%d %.2f%%" % (k, 100 * o[str(k)]) for k in K_LIST))

    (OUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    with (OUT / "rows.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print()
    print("写入", OUT)


if __name__ == "__main__":
    main()
