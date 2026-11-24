"""Lite 300 定位瓶颈审计汇总：回答用户的四个问题，不加别的东西。

用法：python summarize_bottleneck.py --rundir runs/early-probes/007-预研/<ts>-bottleneck
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

R002 = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    rows = []
    for line in open(os.path.join(args.rundir, "bottleneck_lite300.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        rows.append(r)
    rows.sort(key=lambda r: r["iid"])
    N = len(rows)

    single = [r for r in rows if labels[r["iid"]]["m"]["S1"] == 1]
    multi = [r for r in rows if labels[r["iid"]]["m"]["S1"] >= 2]
    n_multi = len(multi)

    print("# Lite 300 定位瓶颈审计\n")
    print(f"- 审计题数 **{N}**（Lite 300 官方名单中 `m>=1` 的题；`m=0` 的 6 题无函数级目标，不进审计）")
    print(f"- 单函数题 **{len(single)}**、多函数题 **{n_multi}**")
    print(f"- 全部 300 题 `n_gold_files == 1`（Lite 300 无多文件题）")
    print(f"\n> 本节**只回答用户提出的四个问题**，不设计算法、不设判据门槛、不提出建议。\n")

    # =====================================================================
    print("## 问题 1：文件层——真实文件进入 S0 各名次档的题数\n")
    print("| 名次档 | 全部真实文件都在该档内 | 占全部 | 仅看多函数题 |")
    print("|---|---:|---:|---:|")
    for k in ("1", "5", "10", "20", "50"):
        allk = sum(1 for r in rows if r["all_files_in_topk"][k])
        mk = sum(1 for r in multi if r["all_files_in_topk"][k])
        print(f"| 前 {k} | **{allk}** | {pct(allk, N):.2f}% | {mk}/{n_multi} = {pct(mk, n_multi):.2f}% |")

    ranks = [r["best_file_rank"] for r in rows if r["best_file_rank"]]
    print(f"\n- 最佳真实文件名次：中位 **{st.median(ranks):.0f}**、"
          f"p25 {st.quantiles(ranks, n=4)[0]:.0f}、p75 {st.quantiles(ranks, n=4)[2]:.0f}、最大 {max(ranks)}")
    print(f"- 真实文件**完全没进** S0 前 50 的题："
          f"**{sum(1 for r in rows if not r['all_files_in_topk']['50'])}** / {N} = "
          f"{pct(sum(1 for r in rows if not r['all_files_in_topk']['50']), N):.2f}%")

    # =====================================================================
    print("\n## 问题 2：函数层——真实函数是否都在该文件的函数索引里\n")
    tot_fn = sum(r["n_gold"] for r in rows)
    in_idx = sum(1 for r in rows for v in r["in_index"].values() if v)
    print("| 范围 | 真实函数数 | 在索引中 | 占比 |")
    print("|---|---:|---:|---:|")
    print(f"| 全部 {N} 题 | {tot_fn} | **{in_idx}** | {pct(in_idx, tot_fn):.2f}% |")

    # 限制在「真实文件已进前 10」的题
    sub = [r for r in rows if r["all_files_in_topk"]["10"]]
    sub_fn = sum(r["n_gold"] for r in sub)
    sub_in = sum(1 for r in sub for v in r["in_index"].values() if v)
    print(f"| 其中「真实文件已进前 10」的 {len(sub)} 题 | {sub_fn} | **{sub_in}** | "
          f"{pct(sub_in, sub_fn):.2f}% |")
    missing = [(r["iid"], k) for r in rows for k, v in r["in_index"].items() if not v]
    print(f"\n- **索引缺失的真实函数共 {len(missing)} 个**"
          f"{'（无缺失）' if not missing else ''}")
    if missing:
        for iid, k in missing[:10]:
            print(f"    - `{iid}` → `{k.replace(chr(0), ' / ')}`")

    # =====================================================================
    print("\n## 问题 3：候选层——函数检索各深度覆盖的真实函数\n")
    print("### 3.1 全仓函数检索（B1 全局序）\n")
    print("| 深度 | 覆盖真实函数 | 逐目标召回 | 完整覆盖题数 | 占全部 | 多函数题完整覆盖 |")
    print("|---|---:|---:|---:|---:|---:|")
    for d in ("10", "20", "50", "100"):
        hit = sum(r["cov_by_depth"][d]["hit"] for r in rows)
        ng = sum(r["cov_by_depth"][d]["n_gold"] for r in rows)
        full = sum(1 for r in rows if r["cov_by_depth"][d]["full"])
        mfull = sum(1 for r in multi if r["cov_by_depth"][d]["full"])
        print(f"| 前 {d} | {hit}/{ng} | **{pct(hit, ng):.2f}%** | {full} | "
              f"{pct(full, N):.2f}% | {mfull}/{n_multi} = {pct(mfull, n_multi):.2f}% |")

    print("\n### 3.2 限定在真实文件内的函数检索（诊断用：排除文件定位影响）\n")
    print("| 文件内深度 | 覆盖真实函数 | 逐目标召回 | 完整覆盖题数 | 多函数题完整覆盖 |")
    print("|---|---:|---:|---:|---:|")
    for d in ("1", "3", "5", "10", "20"):
        hit = sum(r["in_file_cov"][d]["hit"] for r in rows)
        ng = sum(r["in_file_cov"][d]["n_gold"] for r in rows)
        full = sum(1 for r in rows if r["in_file_cov"][d]["full"])
        mfull = sum(1 for r in multi if r["in_file_cov"][d]["full"])
        print(f"| 前 {d} | {hit}/{ng} | {pct(hit, ng):.2f}% | {full} | "
              f"{mfull}/{n_multi} = {pct(mfull, n_multi):.2f}% |")

    print("\n### 3.3 单函数题 vs 多函数题（前 10 名）\n")
    print("| 层 | 单函数题逐目标召回@10 | 多函数题逐目标召回@10 |")
    print("|---|---:|---:|")
    for name, key in (("全仓检索", "cov_by_depth"), ("文件内检索", "in_file_cov")):
        s_hit = sum(r[key]["10"]["hit"] for r in single) if key == "cov_by_depth" else \
                sum(r[key]["10"]["hit"] for r in single)
        s_ng = sum(r[key]["10"]["n_gold"] for r in single)
        m_hit = sum(r[key]["10"]["hit"] for r in multi)
        m_ng = sum(r[key]["10"]["n_gold"] for r in multi)
        print(f"| {name} | {pct(s_hit, s_ng):.2f}% | {pct(m_hit, m_ng):.2f}% |")

    # =====================================================================
    print("\n## 问题 4：定位层——四阶段损失分解\n")
    print("> 四类互斥，按流程顺序判定：")
    print("> `L1 文件未找到`（真实文件未进 S0 前 10）→ `L2 函数未获取`（不在该文件函数索引）")
    print("> → `L3 已有候选未深读`（不在函数检索前 100）→ `L4 终端排序丢失`（在前 100 但未进前 10）。\n")
    stages = Counter()
    for r in rows:
        for v in r["stage"].values():
            stages[v] += 1
    tot = sum(stages.values())
    print("| 阶段 | 真实函数数 | 占全部真实函数 | 含义 |")
    print("|---|---:|---:|---|")
    label = {
        "OK_in_top10": "✅ 已在前 10（成功）",
        "L1_file_not_found": "真实文件未进 S0 前 10",
        "L2_func_not_indexed": "文件已到，但函数不在索引",
        "L3_not_in_candidate_pool": "函数在索引，但未进检索前 100",
        "L4_lost_in_ranking": "在前 100，但未进最终前 10",
    }
    for k in ("OK_in_top10", "L1_file_not_found", "L2_func_not_indexed",
              "L3_not_in_candidate_pool", "L4_lost_in_ranking"):
        print(f"| `{k}` | {stages.get(k,0)} | {pct(stages.get(k,0), tot):.2f}% | {label[k]} |")
    print(f"| **合计** | **{tot}** | 100% | — |")

    loss = tot - stages.get("OK_in_top10", 0)
    print(f"\n**失败的真实函数共 {loss} 个**，按阶段占比：")
    for k in ("L1_file_not_found", "L2_func_not_indexed",
              "L3_not_in_candidate_pool", "L4_lost_in_ranking"):
        v = stages.get(k, 0)
        print(f"- `{k}`：{v}（占失败 {pct(v, loss):.1f}%）")

    # 题级视角：每题「最坏的失败阶段」
    print("\n### 题级视角：每题的失败停在哪一阶段（多函数题单列）\n")
    def worst_stage(r):
        order = ["L1_file_not_found", "L2_func_not_indexed",
                 "L3_not_in_candidate_pool", "L4_lost_in_ranking"]
        vs = list(r["stage"].values())
        if all(v == "OK_in_top10" for v in vs):
            return "OK_all_in_top10"
        for k in order:
            if k in vs:
                return k
        return "OK_all_in_top10"
    wc_all = Counter(worst_stage(r) for r in rows)
    wc_multi = Counter(worst_stage(r) for r in multi)
    print("| 停在阶段 | 全部题 | 占全部 | 多函数题 |")
    print("|---|---:|---:|---:|")
    for k in ("OK_all_in_top10", "L1_file_not_found", "L2_func_not_indexed",
              "L3_not_in_candidate_pool", "L4_lost_in_ranking"):
        print(f"| `{k}` | {wc_all.get(k,0)} | {pct(wc_all.get(k,0), N):.1f}% | "
              f"{wc_multi.get(k,0)}/{n_multi} |")

    # =====================================================================
    out = {
        "n_audited": N, "n_single": len(single), "n_multi": n_multi,
        "Q1_file_layer": {f"top{k}": sum(1 for r in rows if r["all_files_in_topk"][k])
                          for k in ("1", "5", "10", "20", "50")},
        "Q1_median_best_file_rank": st.median(ranks),
        "Q2_total_gold_funcs": tot_fn, "Q2_in_index": in_idx,
        "Q2_missing": len(missing),
        "Q3_full_pool": {d: {"hit": sum(r["cov_by_depth"][d]["hit"] for r in rows),
                             "n_gold": sum(r["cov_by_depth"][d]["n_gold"] for r in rows),
                             "full_tasks": sum(1 for r in rows if r["cov_by_depth"][d]["full"])}
                         for d in ("10", "20", "50", "100")},
        "Q3_in_file": {d: {"hit": sum(r["in_file_cov"][d]["hit"] for r in rows),
                           "n_gold": sum(r["in_file_cov"][d]["n_gold"] for r in rows),
                           "full_tasks": sum(1 for r in rows if r["in_file_cov"][d]["full"])}
                       for d in ("1", "3", "5", "10", "20")},
        "Q4_instance_stage": dict(stages),
        "Q4_task_stage": dict(wc_all),
        "Q4_task_stage_multi": dict(wc_multi),
    }
    p = os.path.join(args.rundir, "summary_bottleneck.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
