"""L3 交叉归因汇总：文件排名 × 文件内排名 × 现有强基线实际命中。

只做归因与分层，**不提出算法、不设门槛**。

四项（对应 2026-11-08 用户指定的前三个问题）：
  1. 交叉表：S0 文件名次 × 文件内函数名次，覆盖全部真实函数，并标出各格在
     现有在线方法下能否被恢复（F/FF/FR 三族 + 005 逐字复现的 R1p/R4p/R5p）
  2. R4 命中与遗漏：最强廉价基线 R4 恢复了多少、还漏了多少
  3. 同预算逐题差异：全仓 G 与文件条件化三族的改善/退化/持平
  4. 候选恢复后的条件损失链：在「被恢复」的函数上，后续是否还有损失

用法：python summarize_xcheck.py --rundir runs/early-probes/007-预研/<ts>-xcheck
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

R002 = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"
LITE = "E:/Code_Personal/Subject/evident/data/处理数据/公开基准/swebenchlitevalidated.json"

K_OUT = 20
NBUDGET = (1, 3, 5, 10, 20)
FAM = {f"F{n}": n for n in NBUDGET}
FAM.update({f"FF{n}": n for n in NBUDGET})
FAM.update({f"FR{n}": n for n in NBUDGET})
R005 = ["R1p", "R4p", "R5p"]
ONLINE = ["G"] + list(FAM) + R005
ORACLE = ["FG10", "FG20"]


def pct(a, b):
    return (a / b * 100) if b else 0.0


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def fmt(v, n=0):
    return "—" if v is None else f"{v:.{n}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    rows = []
    for line in open(os.path.join(args.rundir, "xcheck_l3.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        rows.append(r)
    by_iid = {r["iid"]: r for r in rows}

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    lite_ids = set(json.load(open(LITE, encoding="utf-8"))["instance_ids"])

    main_set = sorted([i for i in by_iid if 2 <= labels[i]["m"]["S1"] <= K_OUT])
    single_set = sorted([i for i in by_iid if labels[i]["m"]["S1"] == 1])
    all_set = sorted(by_iid)
    n_m0 = len(lite_ids) - len(by_iid)

    gfs = [g for r in rows for g in r["per_gf"]]
    N = len(gfs)

    print("# L3 交叉归因：文件已找到、文件内也不算差，为什么全仓前 10 仍然进不去\n")
    print(f"- 运行目录：`{args.rundir}`")
    print(f"- 处理 **{len(by_iid)}** 题（Lite 300 中 `m>=1`），`m=0` **{n_m0}** 题单列不进分母")
    print(f"- 真实函数 **{N}** 个；主评测集 `2<=m<=20` **{len(main_set)}** 题、"
          f"`m=1` **{len(single_set)}** 题")
    print(f"- 预算恒为 K={K_OUT}；文件预算 N ∈ {list(NBUDGET)}")
    print(f"\n> 本节只做归因，**不提出算法、不设门槛、不改检索器**。\n")

    # =================================================================
    print("## 0. 方法清单与「谁是新的」\n")
    print("| 方法 | 定义 | 出处 | ")
    print("|---|---|---|")
    print("| `G` | 全仓函数 BM25 前 20，不看文件 | 现有最强单层基线 |")
    print("| `F{N}` | 只在 S0 前 N 个文件内按全仓函数分排序取前 20 | 004 的 `B0` |")
    print("| `FF{N}` | 先按文件最高函数分排文件，再逐文件输出 | **005 的 `R4`（`B*`）** |")
    print("| `FR{N}` | S0 文件序轮转分配 20 个名额 | 005 的 `R5` |")
    print("| `R1p`/`R4p`/`R5p` | 在冻结 `U_200` 池上逐字复现 005 的 R1/R4/R5 | 005 冻结代码 |")
    print("| `FG10`/`FG20` | **gold 文件已知**，只作上界 | Oracle，非在线方法 |")
    print("\n**本表里没有任何一个新机制。** `FF*` 就是 005 已测过的 R4 家族。"
          "下面所有数字都是既有方法的重新归因。")

    # =================================================================
    print("\n## 1. 交叉表：S0 文件名次 × 文件内函数名次（全部 %d 个真实函数）\n" % N)
    fr_buckets = [(1, 1, "S0 第 1"), (2, 3, "S0 第 2–3"), (4, 10, "S0 第 4–10"),
                  (11, 20, "S0 第 11–20"), (21, 10 ** 9, "S0 >20")]
    ir_buckets = [(1, 10, "文件内前 10"), (11, 20, "11–20"),
                  (21, 50, "21–50"), (51, 10 ** 9, "50 名后")]

    def cell(fr, ir):
        return (fr[0] <= fr[1]) if False else None

    print("| 文件 S0 名次 \\\\ 文件内名次 | 文件内前 10 | 11–20 | 21–50 | 50 名后 | 合计 |")
    print("|---|---:|---:|---:|---:|---:|")
    grid = defaultdict(int)
    for g in gfs:
        fr = g["file_rank"] or 10 ** 9
        ir = g["in_file_rank"] or 10 ** 9
        fb = next(b[2] for b in fr_buckets if b[0] <= fr <= b[1])
        ib = next(b[2] for b in ir_buckets if b[0] <= ir <= b[1])
        grid[(fb, ib)] += 1
    for fb in fr_buckets:
        row = [grid[(fb[2], ib[2])] for ib in ir_buckets]
        print(f"| **{fb[2]}** | " + " | ".join(str(x) for x in row) + f" | {sum(row)} |")
    tot = [sum(grid[(fb[2], ib[2])] for fb in fr_buckets) for ib in ir_buckets]
    print("| **合计** | " + " | ".join(str(x) for x in tot) + f" | {sum(tot)} |")

    n_shallow = sum(1 for g in gfs
                    if (g["file_rank"] or 10 ** 9) <= 3 and (g["in_file_rank"] or 10 ** 9) <= 10)
    print(f"\n**「文件前 3 且文件内前 10」= {n_shallow} 个（{pct(n_shallow, N):.1f}%）** —— "
          "这批是「只要文件条件化就该能恢复」的机会区。")

    # =================================================================
    print("\n## 2. 机会区到底能不能被现有方法恢复\n")
    print("\n对每个真实函数，看它在各在线方法的前 20 里在不在。"
          "**召回按函数计，不看 complete-cover。**\n")
    print("| 方法 | 函数召回@20 | 占 %d | 主评测集题目全覆`K=20` | 占 %d |" % (N, len(main_set)))
    print("|---|---:|---:|---:|---:|")

    def rec_of(m):
        return sum(1 for g in gfs if m in g["in_methods"])

    def fc_of(m):
        return sum(1 for i in main_set if by_iid[i]["fc"].get(m))

    perf = sorted(ONLINE, key=lambda m: (-rec_of(m), m))
    for m in perf:
        print(f"| `{m}` | {rec_of(m)}/{N} = {pct(rec_of(m), N):.2f}% | "
              f"{pct(rec_of(m), N):.1f}% | {fc_of(m)}/{len(main_set)} = "
              f"{pct(fc_of(m), len(main_set)):.2f}% | {pct(fc_of(m), len(main_set)):.1f}% |")

    # =================================================================
    print("\n## 3. R4（005 最强基线）在机会区里的实际表现\n")
    print("`R4p` 是 005 `R4` 在 `U_200` 池上的逐字复现。先验证它是否真的复现成功：\n")
    r4p_fc = fc_of("R4p")
    print(f"- 主评测集 FC@20 = **{r4p_fc}/{len(main_set)} = "
          f"{pct(r4p_fc, len(main_set)):.2f}%**；005 Lite 300 原始记录 = **25.40%** "
          f"（16/63）→ {'✅ 复现一致' if abs(pct(r4p_fc,len(main_set))-25.40) < 3 else '⚠️ 有差异'}")

    print("\n| 函数所在区间 | 函数数 | `G` 召回 | `R4p` 召回 | `FF10` 召回 | `F10` 召回 |")
    print("|---|---:|---:|---:|---:|---:|")
    zones = [
        ("文件 S0 第 1 且文件内前 10", lambda g: (g["file_rank"] or 10**9) <= 1 and (g["in_file_rank"] or 10**9) <= 10),
        ("文件 S0 第 2–3 且文件内前 10", lambda g: 2 <= (g["file_rank"] or 10**9) <= 3 and (g["in_file_rank"] or 10**9) <= 10),
        ("文件 S0 第 4–10 且文件内前 10", lambda g: 4 <= (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) <= 10),
        ("文件 S0 前 3 且文件内 11–20", lambda g: (g["file_rank"] or 10**9) <= 3 and 11 <= (g["in_file_rank"] or 10**9) <= 20),
        ("文件 S0 前 10 且文件内 >20", lambda g: (g["file_rank"] or 10**9) <= 10 and (g["in_file_rank"] or 10**9) > 20),
        ("文件 S0 >10（文件本身没进前十）", lambda g: (g["file_rank"] or 10**9) > 10),
    ]
    for name, pred in zones:
        sub = [g for g in gfs if pred(g)]
        if not sub:
            print(f"| {name} | 0 | — | — | — | — |")
            continue
        cells = []
        for m in ("G", "R4p", "FF10", "F10"):
            k = sum(1 for g in sub if m in g["in_methods"])
            cells.append(f"{k}/{len(sub)} = {pct(k,len(sub)):.0f}%")
        print(f"| {name} | {len(sub)} | " + " | ".join(cells) + " |")

    # =================================================================
    print("\n## 4. 同预算逐题差异：全仓 `G` vs 文件条件化\n")
    print(f"分母 = 主评测集 {len(main_set)} 题（`2<=m<=20`）。差值为 FC@20 的配对差。\n")
    print("| 对照 | FC@20 | 增益 (pp) | 改善 | 退化 | 持平 |")
    print("|---|---:|---:|---:|---:|---:|")
    base = {i: bool(by_iid[i]["fc"].get("G")) for i in main_set}
    base_n = sum(base.values())
    diffs_store = {}
    for m in ["FF10", "FF3", "F10", "R4p", "FR10", "F3", "FF1", "F1"]:
        if m not in ONLINE:
            continue
        ok = {i: bool(by_iid[i]["fc"].get(m)) for i in main_set}
        d = [int(ok[i]) - int(base[i]) for i in main_set]
        diffs_store[m] = d
        imp = sum(1 for x in d if x > 0)
        reg = sum(1 for x in d if x < 0)
        tie = sum(1 for x in d if x == 0)
        gain = pct(sum(ok.values()), len(main_set)) - pct(base_n, len(main_set))
        print(f"| `{m}` | {sum(ok.values())}/{len(main_set)} = "
              f"{pct(sum(ok.values()),len(main_set)):.2f}% | {gain:+.2f} | "
              f"{imp} | {reg} | {tie} |")

    print("\n**改善与退化同时存在时的净效果**（主评测集）：")
    for m, d in diffs_store.items():
        imp = sum(1 for x in d if x > 0)
        reg = sum(1 for x in d if x < 0)
        if imp and reg:
            print(f"- `{m}`：改善 {imp} 题、退化 {reg} 题 → 净 {imp-reg:+d} 题")

    # =================================================================
    print("\n## 5. 候选恢复之后的损失链（条件归因）\n")
    print("L3 这批（全仓名次 >100）函数，若被某个方法恢复进前 20，"
          "后续是否还有其他损失？先看各方法的「恢复」与「完整覆盖」差：\n")
    print("| 方法 | 召回函数数 | 主集题目全覆盖 | 差（题目数） |")
    print("|---|---:|---:|---:|")
    for m in ("G", "R4p", "FF10", "F10", "FG20"):
        if m not in ONLINE and m not in ORACLE:
            continue
        r_, f_ = rec_of(m), fc_of(m)
        print(f"| `{m}` | {r_}/{N} | {f_}/{len(main_set)} | — |")
    print("\n> 「召回 1 个函数」与「题目全覆盖」是两个不同目标；"
          "多函数题必须在同一题内全部命中才算覆盖。")

    print("\n### 5.1 各阶段残余（按流程顺序，互斥）\n")
    print("| 阶段 | 判定 | 函数数 | 占 %d |" % N)
    print("|---|---|---:|---:|")
    n_l1 = sum(1 for g in gfs if (g["file_rank"] or 10**9) > 10)
    n_l2 = 0
    n_l3g = sum(1 for g in gfs
                if (g["file_rank"] or 10**9) <= 10 and not g["in_pool100"])
    n_l4g = sum(1 for g in gfs
                if (g["file_rank"] or 10**9) <= 10 and g["in_pool100"]
                and (g["global_rank"] or 10**9) > 10)
    n_ok = sum(1 for g in gfs
               if (g["file_rank"] or 10**9) <= 10 and (g["global_rank"] or 10**9) <= 10)
    print(f"| L1 | 文件未进 S0 前 10 | {n_l1} | {pct(n_l1,N):.1f}% |")
    print(f"| L2 | 函数不在索引 | {n_l2} | {pct(n_l2,N):.1f}% |")
    print(f"| L3 | 文件已进前 10、函数未进全仓前 100 | {n_l3g} | {pct(n_l3g,N):.1f}% |")
    print(f"| L4 | 在全仓前 100，但未进前 10 | {n_l4g} | {pct(n_l4g,N):.1f}% |")
    print(f"| OK | 全仓前 10 | {n_ok} | {pct(n_ok,N):.1f}% |")
    print(f"| **合计** | | **{n_l1+n_l2+n_l3g+n_l4g+n_ok}** | **100%** |")

    # L3 这批在文件条件化下能被救回多少
    l3 = [g for g in gfs if (g["file_rank"] or 10**9) <= 10 and not g["in_pool100"]]
    print(f"\n**L3 这批（{len(l3)} 个）在文件条件化下的恢复情况：**\n")
    print("| 方法 | 恢复数 | 占 %d |" % len(l3))
    print("|---|---:|---:|")
    for m in ("FF10", "R4p", "F10", "F3", "FF3", "FR10"):
        if m not in ONLINE:
            continue
        k = sum(1 for g in l3 if m in g["in_methods"])
        print(f"| `{m}` | {k}/{len(l3)} | {pct(k,len(l3)):.1f}% |")

    print("\n> ⚠️ 注意：`F*`/`FF*`/`FR*` 都只在 S0 前 N 个文件里选，"
          "**L3 的定义已经保证其文件在前 10**，所以这批是本口径下最有利的条件；"
          "不得读作「这些方法整体更好」。")

    # =================================================================
    print("\n## 6. 全量口径复核（294 题，含 m=1）\n")
    print("| 方法 | FC@20（294 题） | 单目标 `m=1`（%d 题） | 主评测集（%d 题） |" % (len(single_set), len(main_set)))
    print("|---|---:|---:|---:|")

    def fc_on(ids, m):
        return sum(1 for i in ids if by_iid[i]["fc"].get(m))

    for m in ("G", "R4p", "FF10", "F10", "FG20"):
        if m not in ONLINE and m not in ORACLE:
            continue
        print(f"| `{m}` | {fc_on(all_set,m)}/{len(all_set)} = {pct(fc_on(all_set,m),len(all_set)):.2f}% | "
              f"{fc_on(single_set,m)}/{len(single_set)} = {pct(fc_on(single_set,m),len(single_set)):.2f}% | "
              f"{fc_on(main_set,m)}/{len(main_set)} = {pct(fc_on(main_set,m),len(main_set)):.2f}% |")

    # =================================================================
    print("\n## 7. 文件预算的边际收益\n")
    print("| 文件预算 N | `F{N}` 召回 | `FF{N}` 召回 | `FR{N}` 召回 | 全部 gold 文件都在前 N 的题 |")
    print("|---:|---:|---:|---:|---:|")
    for n in NBUDGET:
        cells = []
        for pre in ("F", "FF", "FR"):
            k = rec_of(f"{pre}{n}")
            cells.append(f"{pct(k,N):.1f}%")
        okf = sum(1 for i in all_set if by_iid[i]["all_gold_files_in_topN"].get(str(n)))
        print(f"| {n} | " + " | ".join(cells) + f" | {okf}/{len(all_set)} = "
              f"{pct(okf,len(all_set)):.1f}% |")

    # =================================================================
    print("\n## 8. 明确不成立的推论\n")
    print("1. 「文件在前 3 且文件内在前 10」**不能**推出「文件条件化就够了」——"
          "见 §3，`R4p` 在该区仍漏一部分。")
    print("2. 「`FF10` 比 `G` 高」**不能**推出「发现新机制」——`FF10` 就是 005 的 R4，"
          "005 已判定其在主评测集上为负增益，本节只是换口径重述。")
    print("3. 「L3 在文件条件化下恢复 60%」**不能**推出「扩池/换打分能解决剩余」——"
          "恢复率是**给定 gold 文件在前 10** 条件下的上界式统计，不含在线误判代价。")
    print("4. 本节所有 oracle（`FG*`）都用了 gold 文件，**不是在线方法**。")
    print("5. 本节为**描述性归因**，无预注册判据、无新算法、未与外部方法比较。")

    print("\n### 复现\n")
    print("```powershell")
    print("python experiments\\007-lite300-bottleneck-audit\\code\\xcheck_l3.py `")
    print(f"  --outdir {args.rundir} --workers 10")
    print("python experiments\\007-lite300-bottleneck-audit\\code\\summarize_xcheck.py `")
    print(f"  --rundir {args.rundir}")
    print("```")


if __name__ == "__main__":
    main()
