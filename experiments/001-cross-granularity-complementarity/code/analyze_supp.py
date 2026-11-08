"""实验 001 补充分析（事后追加，不改变已登记的 R1–R5 判定）。

动机：R2（函数级召回增量 13 题，未过 15）未通过，但 R4 观察到「B 的前 20 函数的父文件
能在 22/71 题把金文件带回」。R4 属于文件侧，与 R2 的函数侧口径不同。
本脚本只回答一个更锋利的问题：

  对金文件不在 S0 前 10 的题，用「函数排名反推父文件」是否真的优于
  「直接把文件列表放宽到前 20 / 前 50」？

这是用户方案里 C 组（扩大文件范围是否已经足够）的直接对偶，属诊断而非新判据。
"""
from __future__ import annotations

import json
import statistics as st
import sys
from collections import Counter

KFS = ["10", "20", "50", "100"]


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    path = sys.argv[1]
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    ok = [r for r in rows if "error" not in r and r["gold_fn_count"] > 0]
    print(f"# 实验 001 补充分析（事后追加，不改变 R1–R5 判定）\n\n- 输入：`{path}`\n- 可分析题：{len(ok)}")

    miss = [r for r in ok if not r["gold_file_in_top10"]]
    print(f"\n金文件不在 S0 前 10 的题：{len(miss)}\n")

    # S0 自己放宽文件列表能拿到多少
    print("## 1. 同一批题上，S0 直接放宽 vs 函数反推父文件\n")
    print("| 口径 | 命中题数 | 占该批 | 需要检查的文件数上限 |")
    print("|---|---:|---:|---:|")
    s0_20 = sum(1 for r in miss if r["gold_file_s0_rank"] and r["gold_file_s0_rank"] <= 20)
    s0_50 = sum(1 for r in miss if r["gold_file_s0_rank"] and r["gold_file_s0_rank"] <= 50)
    s0_100 = sum(1 for r in miss if r["gold_file_s0_rank"] and r["gold_file_s0_rank"] <= 100)
    print(f"| S0 前 20 文件 | {s0_20} | {pct(s0_20, len(miss)):.1f}% | 20 |")
    print(f"| S0 前 50 文件 | {s0_50} | {pct(s0_50, len(miss)):.1f}% | 50 |")
    print(f"| S0 前 100 文件 | {s0_100} | {pct(s0_100, len(miss)):.1f}% | 100 |")
    back20 = [r for r in miss if set(r["gold_files"]) & set(r["B_top20_parent_files"])]
    print(f"| B 前 20 函数的父文件 | {len(back20)} | {pct(len(back20), len(miss)):.1f}% | "
          f"≤{max((len(r['B_top20_parent_files']) for r in miss), default=0)} |")

    print("\n判读要点：函数反推父文件要能与「S0 前 20 / 前 50」比较，"
          "只有优于同等检查量的放宽才算增量；若只是介于两者之间，说明它等价于「稍微放宽文件列表」。")

    # 交集 / 独占
    set_back = {r["iid"] for r in back20}
    set_s0_20 = {r["iid"] for r in miss if r["gold_file_s0_rank"] and r["gold_file_s0_rank"] <= 20}
    set_s0_50 = {r["iid"] for r in miss if r["gold_file_s0_rank"] and r["gold_file_s0_rank"] <= 50}
    print("\n## 2. 与 S0 的直接对照\n")
    print(f"- 函数反推独有（S0 前 20 拿不到）：**{len(set_back - set_s0_20)}** 题")
    print(f"- S0 前 20 独有（函数反推拿不到）：{len(set_s0_20 - set_back)} 题")
    print(f"- 两者共有：{len(set_back & set_s0_20)} 题")
    print(f"- 函数反推独有（S0 前 50 也拿不到）：**{len(set_back - set_s0_50)}** 题")
    if set_back - set_s0_50:
        print("  题号：" + ", ".join(sorted(set_back - set_s0_50)))

    # C 组：把文件范围放到 100 再看函数
    print("\n## 3. C 组（S0 前 100 文件内检索函数）相对 A 的增量\n")
    print("| K | A | C | C 新增 | 说明 |")
    print("|---|---:|---:|---:|---|")
    for k in KFS:
        a = {r["iid"] for r in ok if r["A_first_hit"][k] is not None}
        c = {r["iid"] for r in ok if r["C_first_hit"][k] is not None}
        print(f"| {k} | {len(a)} | {len(c)} | {len(c - a)} | 只放宽文件范围、不做全仓函数检索 |")

    # 全仓函数检索的代价
    print("\n## 4. 成本对照（为什么 B 即便有效也未必值得）\n")
    nf = [r["n_functions"] for r in ok]
    print(f"- 全仓函数检索需索引的函数单元：中位 {st.median(nf):.0f}，均值 {st.mean(nf):.0f}，最大 {max(nf)}")
    print(f"- A 组只需在 10 个文件内检索，函数单元中位 {st.median([r['n_fn_in_top10'] for r in ok]):.0f}")
    print(f"- 索引规模比（B / A）：中位 "
          f"{st.median([r['n_functions']/max(1,r['n_fn_in_top10']) for r in ok]):.1f} 倍")

    print("\n## 5. 结论（补充口径，不改登记判定）\n")
    only_vs_20 = len(set_back - set_s0_20)
    only_vs_50 = len(set_back - set_s0_50)
    if only_vs_50 == 0:
        print(f"- 函数反推父文件在 S0 前 50 之外**没有独占收益**（{only_vs_50} 题）。"
              "即它等价于「把文件列表放宽到约 50」，而这一步不需要函数级证据。")
    else:
        print(f"- 函数反推父文件在 S0 前 50 之外仍有 {only_vs_50} 题独占命中，"
              "说明存在少量「靠函数才能拿到的文件」。")
    print(f"- 相对 S0 前 20 的独占命中 {only_vs_20} 题。")


main()
