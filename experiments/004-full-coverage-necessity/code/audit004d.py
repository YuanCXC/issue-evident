"""004-A 审计补充：B 类的结构分层（避免新方法只在最容易的一档上取胜）。

检查：
  1. B 类（415 题）里单文件 / 多文件各多少？
  2. B 类的目标数分布、目标在池中的名次分布；
  3. L=20 内的 B 类（只在四基线 top20 并集里挑）有多少、结构如何；
  4. 若只在 L=20 内做选择，空间到底有多大（1.98pp 来自哪些题）。
"""
from __future__ import annotations

import json
import os
import statistics as st
from collections import Counter

RUN = "E:/Code_Personal/Subject/evident/runs/early-probes/004/20261108T1159-4c7e1a2b"
BASES = ("B0", "B1", "B2", "B3")
K = 20


def pct(a, b):
    return (a / b * 100) if b else 0.0


def act(r, b):
    return all(g.get(b) and g[b] <= K for g in r["gold_ranks"])


def orc(r, L):
    return all(any(g.get(b) and g[b] <= L for b in BASES) for g in r["gold_ranks"])


def main():
    rows = [json.loads(l) for l in
            open(os.path.join(RUN, "audit004a_gold_ranks.jsonl"), encoding="utf-8")]
    N = len(rows)
    print(f"# 004-A 审计补充：B 类结构分层\n\n- 主评测集 {N} 题")

    # ---------- 1. B 类结构 ----------
    print("\n## 1. B 类（415 题）的结构分层\n")
    B = [r for r in rows if orc(r, 200) and not act(r, "B0")]
    files = Counter(len({g["path"] for g in r["gold_ranks"]}) for r in B)
    single = sum(v for k, v in files.items() if k == 1)
    print("| 维度 | 单文件 | 多文件 |")
    print("|---|---:|---:|")
    print(f"| 题数 | {single} | {len(B)-single} |")
    print(f"| 占比 | {pct(single, len(B)):.1f}% | {pct(len(B)-single, len(B)):.1f}% |")
    print(f"\n按 gold 文件数分布：{dict(sorted(files.items()))}")

    gdist = Counter(r["n_gold"] for r in B)
    print(f"\n`|G|` 分布：{dict(sorted(gdist.items()))}")
    print(f"`|G|` 中位 {st.median([r['n_gold'] for r in B]):.0f}、"
          f"均值 {st.mean([r['n_gold'] for r in B]):.1f}")

    # ---------- 2. 目标在池中的名次 ----------
    print("\n## 2. B 类目标在四基线中最优名次的分布\n")
    best_ranks = []
    for r in B:
        for g in r["gold_ranks"]:
            vals = [g[b] for b in BASES if g.get(b)]
            best_ranks.append(min(vals) if vals else 10 ** 9)
    buckets = Counter()
    for x in best_ranks:
        if x <= 20:
            buckets["<=20"] += 1
        elif x <= 50:
            buckets["21-50"] += 1
        elif x <= 100:
            buckets["51-100"] += 1
        elif x <= 200:
            buckets["101-200"] += 1
        else:
            buckets[">200"] += 1
    print("| 最优名次区间 | 目标数 | 占比 |")
    print("|---|---:|---:|")
    for k in ("<=20", "21-50", "51-100", "101-200", ">200"):
        n = buckets.get(k, 0)
        print(f"| {k} | {n} | {pct(n, len(best_ranks)):.1f}% |")

    # ---------- 3. 最难的那部分：所有目标都在 top20 内，只是 B0 没挑中 ----------
    print("\n## 3. 「全在 top20 内、只是没挑中」的题（L=20 内的空间）\n")
    B20 = [r for r in B if orc(r, 20)]
    print(f"L=20 的 oracle 覆盖 {sum(1 for r in rows if orc(r, 20))} 题，"
          f"其中 B0 未覆盖 = **{len(B20)}** 题 = **{pct(len(B20), N):.2f}%**")
    if B20:
        f20 = Counter(len({g["path"] for g in r["gold_ranks"]}) for r in B20)
        s20 = sum(v for k, v in f20.items() if k == 1)
        print(f"- 单文件 {s20}、多文件 {len(B20)-s20}")
        print(f"- `|G|` 分布 {dict(sorted(Counter(r['n_gold'] for r in B20).items()))}")
        print(f"\n> 这 {len(B20)} 题是「同一个 20 元素并集里，理想选择器能全中、B0 不能」——"
              f"**不加深池子、只改挑选方式**的全部空间就是这 {pct(len(B20), N):.2f}pp。")

    # ---------- 4. 逐 L 的结构分解 ----------
    print("\n## 4. 逐 L 的 B 类结构（看清空间从哪来）\n")
    print("| L | B 类题数 | 单文件 | 多文件 | `|G|` 中位 | 新增题数 |")
    print("|---:|---:|---:|---:|---:|---:|")
    prev = 0
    for L in (20, 50, 100, 200, 500):
        bl = [r for r in rows if orc(r, L) and not act(r, "B0")]
        fl = Counter(len({g["path"] for g in r["gold_ranks"]}) for r in bl)
        sl = sum(v for k, v in fl.items() if k == 1)
        med = st.median([r["n_gold"] for r in bl]) if bl else 0
        print(f"| {L} | {len(bl)} | {sl} | {len(bl)-sl} | {med:.0f} | +{len(bl)-prev} |")
        prev = len(bl)

    print("\n> **关键读法**：从 L=20 到 L=500，B 类从 "
          f"{len(B20)} 涨到 {len([r for r in rows if orc(r, 500) and not act(r, 'B0')])}，"
          f"新增的绝大部分是**多文件、`|G|` 更大**的题。")
    print("> 也就是说：池子挖深带来的空间，主要来自更难的题；"
          "而 L=20 内那 1.98pp 才是「纯靠挑选」能拿到的全部。")

    # ---------- 5. 结论 ----------
    print("\n## 5. 对下一步的含义\n")
    print(f"1. **纯挑选空间只有 {pct(len(B20), N):.2f}pp**（L=20 内），"
          f"若方法只在已有 top20 内重排，天花板就是它。")
    print(f"2. **L=200 的空间 {pct(len(B), N):.2f}%（415 题）绝大多数分布在多文件、"
          f"`|G|` ≥ 2 的题上**，这些题的共同特点是「目标散落在池子的中后段」，"
          f"必须先把它们捞上来，再谈挑选。")
    print(f"3. 因此下一步的正当问题不是「怎么在 top20 里重排」，"
          f"而是「**怎么用在线可计算信号判断某个中后段候选是否值得占用一个名额**」。")

    out = {
        "B_total": len(B),
        "B_single_file": single,
        "B_multi_file": len(B) - single,
        "B_g_dist": dict(sorted(gdist.items())),
        "best_rank_buckets": {k: buckets.get(k, 0) for k in
                              ("<=20", "21-50", "51-100", "101-200", ">200")},
        "B20_n": len(B20),
        "B20_pct": round(pct(len(B20), N), 2),
        "by_L": {str(L): len([r for r in rows if orc(r, L) and not act(r, "B0")])
                 for L in (20, 50, 100, 200, 500)},
    }
    p = os.path.join(RUN, "audit004a_Bclass.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


main()
