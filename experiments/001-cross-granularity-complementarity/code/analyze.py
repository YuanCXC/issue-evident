"""实验 001 分析：读 results.jsonl，按预注册判据 R1–R5 出表。

用法：python analyze.py runs/early-probes/001/<dir>/results.jsonl
"""
from __future__ import annotations

import json
import os
import statistics as st
import sys
from collections import Counter

KFS = ["10", "20", "50", "100"]
R1_TOL_PP = 5.0
R2_MIN = 15
R3_MAX_MEDIAN = 10
R4_MIN = 10


def load(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        rows.append(json.loads(line))
    return rows


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    path = sys.argv[1]
    rows = load(path)
    errs = [r for r in rows if "error" in r]
    ok = [r for r in rows if "error" not in r]
    n = len(rows)
    print(f"# 实验 001 分析\n\n- 输入：`{path}`\n- 题目总数 {n}，成功 {len(ok)}，异常 {len(errs)}")
    if errs:
        print("\n异常分布：", dict(Counter(r["error"] for r in errs)))

    # ---------- R1: file Hit@10 vs frozen S0 (73.7) ----------
    hit10 = sum(1 for r in ok if r["gold_file_in_top10"])
    hit100 = sum(1 for r in ok if r["gold_file_in_top100"])
    h10, h100 = pct(hit10, len(ok)), pct(hit100, len(ok))
    dev = h10 - 73.7
    print("\n## R1 文件级重建等价性\n")
    print("| 指标 | 本次重建 | 历史冻结 S0 | 偏差 |")
    print("|---|---:|---:|---:|")
    print(f"| File Hit@10 | {h10:.1f}% | 73.7% | {dev:+.1f}pp |")
    print(f"| File Hit@100 | {h100:.1f}% | 92.3% | {h100-92.3:+.1f}pp |")
    r1_ok = abs(dev) <= R1_TOL_PP
    print(f"\n判定：{'通过' if r1_ok else '未通过'}（容差 ±{R1_TOL_PP}pp）")
    if not r1_ok:
        print("> 本次文件检索器与冻结 S0 不等价，以下互补性数字按「不同基线」解读，"
              "不得直接与 §3 的 S0 数字并列。")

    # ---------- function-level recall per group ----------
    print("\n## 函数级召回（题数，分母 = 有 gold 函数的题）\n")
    withgold = [r for r in ok if r["gold_fn_count"] > 0]
    print(f"有 gold 函数标签的题：{len(withgold)} / {len(ok)}\n")
    print("| 组 | " + " | ".join(f"K={k}" for k in KFS) + " |")
    print("|---|" + "---:|" * len(KFS))
    for g in ("A", "B", "C"):
        cells = []
        for k in KFS:
            c = sum(1 for r in withgold if r[f"{g}_first_hit"][k] is not None)
            cells.append(f"{c} ({pct(c, len(withgold)):.1f}%)")
        print(f"| {g} | " + " | ".join(cells) + " |")
    d20 = sum(1 for r in withgold if r.get("D_union_hit20"))
    print(f"| D（A∪B，2K 预算） | {d20} ({pct(d20, len(withgold)):.1f}%) | — | — | — |")

    # ---------- R2: incremental recall B - A ----------
    print("\n## R2 互补性：B 相对 A 的增量（主判据）\n")
    print("| K | A 命中 | B 命中 | B 新增 | A 新增 | 两者都一样 | 增量占比 |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    r2 = {}
    for k in KFS:
        a = {r["iid"] for r in withgold if r[f"A_first_hit"][k] is not None}
        b = {r["iid"] for r in withgold if r[f"B_first_hit"][k] is not None}
        only_b = b - a
        only_a = a - b
        both = a & b
        r2[k] = len(only_b)
        print(f"| {k} | {len(a)} | {len(b)} | **{len(only_b)}** | {len(only_a)} | {len(both)} | "
              f"{pct(len(only_b), len(withgold)):.1f}% |")
    inc20 = r2["20"]
    print(f"\n判定：K=20 时增量 {inc20} 题，门槛 ≥{R2_MIN} → "
          f"{'通过，动机成立' if inc20 >= R2_MIN else '**未通过，跨粒度联合推断的主要动机不成立**'}")

    # ---------- R3: rank distribution of B hits ----------
    print("\n## R3 预算现实性：B 命中的名次分布\n")
    ranks = [r["B_first_hit"]["100"] for r in withgold if r["B_first_hit"]["100"] is not None]
    if ranks:
        print(f"- 覆盖题目 {len(ranks)}，名次中位 {st.median(ranks):.0f}，均值 {st.mean(ranks):.1f}，"
              f"最小 {min(ranks)}，最大 {max(ranks)}")
        buckets = Counter()
        for x in ranks:
            buckets["1-10" if x <= 10 else "11-20" if x <= 20 else "21-50" if x <= 50 else "51-100"] += 1
        print("\n| 名次区间 | 题数 |")
        print("|---|---:|")
        for b in ("1-10", "11-20", "21-50", "51-100"):
            print(f"| {b} | {buckets.get(b, 0)} |")
        med = st.median(ranks)
        print(f"\n判定：中位名次 {med:.0f}，门槛 ≤{R3_MAX_MEDIAN} → "
              f"{'预算内可达' if med <= R3_MAX_MEDIAN else '**多数命中超出小预算可达范围**'}")
    else:
        print("B 在前 100 名内无命中。")

    # ---------- R4: function -> file backflow ----------
    print("\n## R4 函数证据回流文件的空间\n")
    miss = [r for r in withgold if not r["gold_file_in_top10"]]
    print(f"金文件不在 S0 前 10 的题：{len(miss)}")
    if miss:
        back = [r for r in miss if set(r["gold_files"]) & set(r["B_top20_parent_files"])]
        print(f"其中 B 的前 20 函数能把金文件带回的题：**{len(back)}**")
        print(f"\n判定：{len(back)} 题，门槛 ≥{R4_MIN} → "
              f"{'回流空间可测' if len(back) >= R4_MIN else '**回流空间不足**'}")
        rk = [r["gold_file_s0_rank"] for r in miss if r["gold_file_s0_rank"]]
        if rk:
            print(f"\n这些题金文件的 S0 名次：中位 {st.median(rk):.0f}，均值 {st.mean(rk):.1f}")

    # ---------- R5: function-side gain when file already correct ----------
    print("\n## R5 文件已对的题里，函数侧是否还有增量\n")
    hitf = [r for r in withgold if r["gold_file_in_top10"]]
    print(f"金文件已在 S0 前 10 的题：{len(hitf)}")
    print("\n| K | A 命中 | B 命中 | B 新增 |")
    print("|---|---:|---:|---:|")
    for k in KFS:
        a = sum(1 for r in hitf if r["A_first_hit"][k] is not None)
        b = sum(1 for r in hitf if r["B_first_hit"][k] is not None)
        print(f"| {k} | {a} | {b} | {b-a:+d} |")

    # ---------- cost ----------
    print("\n## 成本\n")
    walls = [r.get("wall_s", 0) for r in ok]
    t = Counter()
    for r in ok:
        for k, v in r.get("timing", {}).items():
            t[k] += v
    print(f"- 单题墙钟：中位 {st.median(walls):.1f}s，均值 {st.mean(walls):.1f}s，最大 {max(walls):.1f}s")
    print(f"- 总墙钟：{sum(walls)/60:.1f} min")
    print("- 分环节累计（秒）：" + "，".join(f"{k} {v:.0f}" for k, v in t.items()))

    # ---------- stop verdict ----------
    print("\n## 综合判定（按预注册）\n")
    verdict_ok = r1_ok and inc20 >= R2_MIN
    print(f"- R1 等价性：{'通过' if r1_ok else '未通过'}")
    print(f"- R2 互补性：{inc20} 题（门槛 {R2_MIN}）→ {'通过' if inc20 >= R2_MIN else '未通过'}")
    if r3 := (ranks and st.median(ranks) <= R3_MAX_MEDIAN):
        print(f"- R3 预算现实性：{'通过' if r3 else '未通过'}")
    print()
    if verdict_ok:
        print("**动机成立**：存在 S0 未利用的独立函数级信号，可继续研究联合推断机制。")
        print("注意：互补性存在 ≠ 联合推断算法可行；下一步仍须证明新规则能可靠识别这些候选。")
    else:
        print("**停止跨粒度候选方向**：全仓函数检索未带来预算内的有效独立候选，"
              "文件—函数联合推断在本任务集上的主要动机不成立。")
        print("结论只归属「当前 300 题 + 当前自建检索器」，不推广为「联合推断无效」。")


main()
