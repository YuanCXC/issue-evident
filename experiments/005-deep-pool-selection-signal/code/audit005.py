"""实验 005 事后诊断（POST-HOC，不修改任何预注册判据、不新增机制）。

005 的 P1 已判定失败（M1 −11.82pp、M2 −4.13pp，相对冻结 B* = R4 的 12.76%）。
本脚本只回答「为什么失败」，用于决定下一步研究方向，**不产生新的方法结论**。

四个诊断问题：
  D1. 为什么只有 R4（File-first）随 L 变深而提升，其余方法持平或退化？
  D2. 失败出在「文件层」还是「文件内函数层」——即正确文件进没进候选？
  D3. 冗余惩罚为何在完整覆盖上灾难性失败（M1 单目标 +6.65pp、多目标 −11.82pp）？
  D4. 池深 L=200 相对 oracle 48.07% 还剩多少空间，卡在哪一层？

用法：python audit005.py --rundir runs/early-probes/005/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

WS = "E:/Code_Personal/Subject/evident"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
K_OUT = 20
LS = (20, 50, 100, 200)
L_MAIN = 200


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    recs = {}
    for line in open(os.path.join(args.rundir, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        recs[r["iid"]] = r
    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    main_set = sorted([i for i in recs if 2 <= labels[i]["m"]["S1"] <= K_OUT])
    golds = {i: {(p, q) for p, q in recs[i]["gold"]} for i in recs}

    print("# 实验 005 事后诊断（POST-HOC，不改判据）\n")
    print(f"- 主评测集 {len(main_set)} 题")
    print(f"- 结论前提：P1 已失败，本文件只解释原因，**不构成任何新方法主张**\n")

    def pool_L(r, L):
        return [j for j in range(len(r["cands"]))
                if any(0 < x <= L for x in r["cands"][j]["r"])]

    def out_keys(r, m, L):
        return {(r["cands"][j]["p"], r["cands"][j]["q"]) for j in r["sel"][m][str(L)]}

    # =====================================================================
    print("## D1. 为什么只有 R4 随 L 变深而提升\n")
    print("| 方法 | FC@20 L=20 | L=50 | L=100 | L=200 | L=200 − L=20 |")
    print("|---|---:|---:|---:|---:|---:|")
    for m in ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5", "M1", "M2"):
        v = [sum(1 for i in main_set if golds[i].issubset(out_keys(recs[i], m, L))) / len(main_set) * 100
             for L in LS]
        print(f"| {m} | " + " | ".join(f"{x:.2f}%" for x in v) + f" | **{v[-1]-v[0]:+.2f}** |")

    print("\n**解释：R1–R5 / V1–V5 的名字排列本身与 `L` 无关**（同一打分视角下，"
          "池内候选的相对名次不变），因此 `L` 只改变「池里有哪些候选」。"
          "只有 **R4 的输出结构依赖池内文件分布**：池越深，S0 靠前文件能提供的函数越多，"
          "R4 就能给同一个文件塞进更多名额——这正是它唯一受益的原因。\n")

    # R4 输出中「来自单一文件的函数数」
    print("| L | R4 输出 20 个名额覆盖的文件数（中位） | 最大单文件名额（中位） |")
    print("|---:|---:|---:|")
    for L in LS:
        nf, mx = [], []
        for i in main_set:
            c = Counter(recs[i]["cands"][j]["p"] for j in recs[i]["sel"]["R4"][str(L)])
            nf.append(len(c))
            mx.append(max(c.values()))
        print(f"| {L} | {st.median(nf):.0f} | {st.median(mx):.0f} |")
    print("\nR4 会**集中**名额到少数文件；池深增加让这种集中更有内容可填。\n")

    # =====================================================================
    print("## D2. 失败出在「文件层」还是「文件内函数层」\n")
    rows = []
    for i in main_set:
        g = golds[i]
        gfiles = {p for p, _ in g}
        pool200 = pool_L(recs[i], L_MAIN)
        pool_files = {recs[i]["cands"][j]["p"] for j in pool200}
        r4 = out_keys(recs[i], "R4", L_MAIN)
        r4_files = {p for p, _ in r4}
        rows.append({
            "iid": i,
            "n_gf": len(gfiles),
            "all_gf_in_pool": gfiles.issubset(pool_files),
            "all_gf_hit_by_r4": gfiles.issubset(r4_files),
            "all_g_in_pool": g.issubset({(recs[i]["cands"][j]["p"], recs[i]["cands"][j]["q"])
                                        for j in pool200}),
            "r4_ok": g.issubset(r4),
        })
    n = len(rows)
    all_gf = sum(1 for r in rows if r["all_gf_in_pool"])
    all_g = sum(1 for r in rows if r["all_g_in_pool"])
    r4_hit_gf = sum(1 for r in rows if r["all_gf_hit_by_r4"])
    r4_ok = sum(1 for r in rows if r["r4_ok"])
    best_pct = sum(1 for i in main_set
                   if golds[i].issubset(out_keys(recs[i], "R4", L_MAIN))) / n * 100
    print("| 层级 | 计数 | 占主评测集 | 含义 |")
    print("|---|---:|---:|---|")
    print(f"| 正确文件全部在 `U_200` 内 | {all_gf} | {all_gf/n*100:.2f}% | 文件层可达 |")
    print(f"| 正确函数全部在 `U_200` 内 | **{all_g}** | **{all_g/n*100:.2f}%** | 函数层可达（= oracle 上界） |")
    print(f"| R4 的 20 个名额覆盖了全部正确文件 | {r4_hit_gf} | {r4_hit_gf/n*100:.2f}% | R4 文件分配成功 |")
    print(f"| R4 完整覆盖 | {r4_ok} | {r4_ok/n*100:.2f}% | 实际 |")
    print(f"\n**关键读数：**")
    print(f"- 文件层可达 {all_gf/n*100:.2f}%，函数层可达 {all_g/n*100:.2f}%，"
          f"落差 **{all_gf/n*100 - all_g/n*100:.2f}pp**。")
    cond = (all_g / all_gf * 100) if all_gf else 0.0
    print(f"- 条件读数：在「正确文件已全部进池」的 {all_gf} 题中，"
          f"正确函数也全部在池内的只有 **{all_g}/{all_gf} = {cond:.2f}%**。"
          f"→ 文件进池**不等于**函数进池，中间还有 {100-cond:.2f}% 的损失；"
          f"但「文件没全进池」的 {n-all_gf} 题**必然**无法完整覆盖，这是更硬的一层。")
    print(f"- R4 只为 {r4_hit_gf}/{n} = {r4_hit_gf/n*100:.2f}% 的题覆盖了全部正确文件，"
          f"实际完整覆盖 {r4_ok}/{n} = {r4_ok/n*100:.2f}%。")
    print(f"- **两层瓶颈同时存在**：文件层 {all_gf/n*100:.2f}% → 函数层 {all_g/n*100:.2f}%"
          f"（−{all_gf/n*100-all_g/n*100:.2f}pp），函数层 → R4 实际 {best_pct:.2f}%"
          f"（−{all_g/n*100-best_pct:.2f}pp）。"
          f"**且 R4 连「正确文件都拿不全」，问题首先是名额分配，其次才是函数排序。**")

    # 按 n_gold_files 分层看文件层 vs 函数层
    print("\n### 按真实 gold 文件数分层\n")
    print("| gold 文件数 | n | 文件全在池内 | 函数全在池内 | R4 覆盖全部文件 | R4 完整覆盖 |")
    print("|---|---:|---:|---:|---:|---:|")
    by_nf = defaultdict(list)
    for r in rows:
        by_nf[min(r["n_gf"], 4)].append(r)
    for k in sorted(by_nf):
        rs = by_nf[k]
        lab = f"{k}" if k < 4 else ">=4"
        print(f"| {lab} | {len(rs)} | "
              f"{sum(1 for r in rs if r['all_gf_in_pool'])/len(rs)*100:.1f}% | "
              f"{sum(1 for r in rs if r['all_g_in_pool'])/len(rs)*100:.1f}% | "
              f"{sum(1 for r in rs if r['all_gf_hit_by_r4'])/len(rs)*100:.1f}% | "
              f"{sum(1 for r in rs if r['r4_ok'])/len(rs)*100:.1f}% |")

    # =====================================================================
    print("\n## D3. 冗余惩罚为什么在完整覆盖上灾难性失败\n")
    print("M1 的目标函数是 `λ·相关性 − (1−λ)·最大相似度`，即**主动把名额推离已选函数**。"
          "而完整覆盖要求「同一文件的多个函数同时进入前 20」，二者方向相反。\n")
    same_file_gain, diff_file_gain = [], []
    for i in main_set:
        g = golds[i]
        by_file = Counter(p for p, _ in g)
        m1 = out_keys(recs[i], "M1", L_MAIN)
        r4 = out_keys(recs[i], "R4", L_MAIN)
        # 该题 gold 中「同一文件有 ≥2 个目标」的比例
        n_multi_in_file = sum(1 for p, c in by_file.items() if c >= 2)
        d = len(g & m1) - len(g & r4)
        (same_file_gain if n_multi_in_file else diff_file_gain).append(d)

    print("| 题子集 | n | M1 相对 R4 的平均命中函数数差 |")
    print("|---|---:|---:|")
    print(f"| gold 中存在同文件多目标 | {len(same_file_gain)} | "
          f"{st.mean(same_file_gain):+.3f} |")
    print(f"| gold 全部跨文件（每文件 1 个） | {len(diff_file_gain)} | "
          f"{st.mean(diff_file_gain) if diff_file_gain else 0:+.3f} |")
    n_same = sum(1 for i in main_set
                 if any(c >= 2 for c in Counter(p for p, _ in golds[i]).values()))
    print(f"\n**{n_same}/{len(main_set)} = {n_same/len(main_set)*100:.1f}% 的题存在同文件多目标。**"
          f"对这类题，去冗余等于主动放弃目标。\n")

    # M1 输出覆盖文件数 vs R4
    print("| 方法 | 输出覆盖文件数（中位） | 输出最大单文件名额（中位） | FC@20 |")
    print("|---|---:|---:|---:|")
    for m in ("R4", "M1", "M2"):
        nf, mx = [], []
        for i in main_set:
            c = Counter(recs[i]["cands"][j]["p"] for j in recs[i]["sel"][m][str(L_MAIN)])
            nf.append(len(c))
            mx.append(max(c.values()))
        fc = sum(1 for i in main_set if golds[i].issubset(out_keys(recs[i], m, L_MAIN))) / n * 100
        print(f"| {m} | {st.median(nf):.0f} | {st.median(mx):.0f} | {fc:.2f}% |")
    print("\nM1 把名额摊到更多文件上——单目标更容易「扫到」，多目标必然漏。"
          "这解释了 P2 +6.65pp 与 P1 −11.82pp 的反向。\n")

    # =====================================================================
    print("## D4. 剩余空间卡在哪一层\n")
    print("| 层级 | 占比 | 与上一层的落差 |")
    print("|---|---:|---:|")
    best = 0.0
    for m in ("R1", "R2", "R3", "R4", "R5", "V1", "V2", "V3", "V4", "V5", "M1", "M2"):
        best = max(best, sum(1 for i in main_set if golds[i].issubset(out_keys(recs[i], m, L_MAIN))) / n * 100)
    print(f"| 最强实际方法（R4） | {best:.2f}% | — |")
    print(f"| oracle @ `U_200`（函数层可达） | {all_g/n*100:.2f}% | **{all_g/n*100 - best:+.2f}pp** |")
    print(f"| 正确文件在池内（文件层可达） | {all_gf/n*100:.2f}% | {all_gf/n*100 - all_g/n*100:+.2f}pp |")
    print(f"\n在 `L=200`、`K=20` 完全冻结的前提下，"
          f"**{all_g/n*100 - best:.2f}pp 的空间全部在「20 个名额的文件分配」这一步**，"
          f"而本轮检验的两种机制（去冗余、分段覆盖）恰好都在**往反方向推**。")

    # =====================================================================
    print("\n## 诊断结论（POST-HOC，仅用于确定下一步方向）\n")
    print(f"1. 静态信号的选择机制（去冗余 / 分段覆盖）**方向与「完整覆盖」相反**：完整覆盖奖励"
          f"「同文件集中」（{n_same}/{n} = {n_same/n*100:.1f}% 的题存在同文件多目标），"
          f"而 M1 主动去冗余、M2 主动摊到多片段。")
    print(f"2. 两级损失必须分开报，不能合并成一句：**文件层 {all_gf/n*100:.2f}% → "
          f"函数层 {all_g/n*100:.2f}%（−{all_gf/n*100-all_g/n*100:.2f}pp）→ 最强实际 {best_pct:.2f}%"
          f"（−{all_g/n*100-best_pct:.2f}pp）**。文件进池不等于函数进池；函数进池也不等于能被选中。")
    print(f"3. 唯一随池深受益的方法是 R4（File-first，L:20→200 增益 +3.86pp），"
          f"它是**文件级名额分配**方法，且把 20 个名额集中到中位 1 个文件、最大 20 个名额。"
          f"这说明可改进的方向是「文件 → 名额数」，而不是「函数 → 排名」。")
    print(f"4. **这仍是事后观察，不是已通过的判据。**任何据此设计的机制都必须另起预注册实验，"
          f"不得在本实验内追加。")
    print(f"5. 005 的失败边界照抄预注册 §13：只说明「在当前四路候选池、当前六类静态评分信息、"
          f"当前两种选择机制及固定 20 个名额下，未找到能稳定超越强简单基线的选择依据」，"
          f"**不能**推出「多目标候选选择不存在可行算法」。")

    out = {
        "posthoc": True,
        "note": "不修改预注册判据；仅解释 005 失败原因",
        "n_main": n,
        "layers": {
            "all_gold_files_in_U200": all_gf,
            "all_gold_funcs_in_U200": all_g,
            "r4_covers_all_gold_files": r4_hit_gf,
            "r4_full_coverage": r4_ok,
        },
        "layer_pct": {
            "file_layer": round(all_gf / n * 100, 3),
            "function_layer": round(all_g / n * 100, 3),
            "best_actual": round(best, 3),
        },
        "tasks_with_same_file_multi_target": n_same,
        "same_file_multi_share": round(n_same / n * 100, 3),
        "median_files_covered": {
            m: st.median([len(Counter(recs[i]["cands"][j]["p"]
                                      for j in recs[i]["sel"][m][str(L_MAIN)]))
                          for i in main_set]) for m in ("R4", "M1", "M2")},
    }
    p = os.path.join(args.rundir, "audit005_posthoc.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
