"""004-A 审计（第三步）：从逐目标名次离线计算二维上界。

核心区分（这是用户指出的数学问题，也是 004 的真实错误）：

  FC@20(B1)          = 「BM25 全局序取前 20」的实际成绩        —— 是**某个排序器**的成绩
  OracleFC@20(U_L)   = 「池深 L 内、预算固定 20、允许理想选择器」的**上界**

两者不是同一个量。004 用前者当后者，因而错误地推出「K=20 已贴近天花板」。

U_L 定义（默认纳入 B3，因为 B3 的轮转序能越过 B0@200 的截断）：
  g ∈ U_L(q)  iff  ∃b ∈ {B0,B1,B2,B3}: rank_b(g) ≤ L
  OracleFC@20(U_L) = 1[ G(q) ⊆ U_L(q) 且 |G(q)| ≤ 20 ]

用法：python audit004c.py --rundir runs/early-probes/004/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter, defaultdict

BASES_ALL = ("B0", "B1", "B2", "B3")
BASES_NO_B3 = ("B0", "B1", "B2")   # 004 原始 U 的构造
K = 20
SCAN_L = [20, 50, 100, 200, 500]


def pct(a, b):
    return (a / b * 100) if b else 0.0


def oracle_full(gold_ranks, L, bases):
    """池深 L、预算 20 下，理想选择器能否完整覆盖。"""
    for g in gold_ranks:
        in_pool = any(g.get(b) is not None and g[b] <= L for b in bases)
        if not in_pool:
            return False
    return True


def actual_full(gold_ranks, K_, base):
    return all(g.get(base) is not None and g[base] <= K_ for g in gold_ranks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    rows = []
    for line in open(os.path.join(args.rundir, "audit004a_gold_ranks.jsonl"), encoding="utf-8"):
        rows.append(json.loads(line))
    N = len(rows)
    print(f"# 004-A 审计（第三步）：二维上界\n\n- 主评测集 {N} 题（`2<=m<=20`）")

    # ---------- 1. 直接否掉我自己上一轮的结论 ----------
    print("\n## 1. 我上一轮的「K=20 已贴近天花板」是错的\n")
    b1_20 = sum(1 for r in rows if actual_full(r["gold_ranks"], 20, "B1"))
    b0_20 = sum(1 for r in rows if actual_full(r["gold_ranks"], 20, "B0"))
    b3_20 = sum(1 for r in rows if actual_full(r["gold_ranks"], 20, "B3"))
    b2_20 = sum(1 for r in rows if actual_full(r["gold_ranks"], 20, "B2"))
    or20 = sum(1 for r in rows if oracle_full(r["gold_ranks"], 20, BASES_ALL))
    print("| 量 | 定义 | 值 |")
    print("|---|---|---:|")
    print(f"| `FC@20(B1)` | 全仓 BM25 前 20 的实际成绩 | **{pct(b1_20, N):.2f}%** ({b1_20}) |")
    print(f"| `FC@20(B0)` | S0 前 10 文件内取前 20 的实际成绩 | {pct(b0_20, N):.2f}% ({b0_20}) |")
    print(f"| `FC@20(B2)` | S0 前 50 文件内取前 20 | {pct(b2_20, N):.2f}% ({b2_20}) |")
    print(f"| `FC@20(B3)` | 前 10 文件轮转 20 名 | {pct(b3_20, N):.2f}% ({b3_20}) |")
    print(f"| **`OracleFC@20(U_20)`** | **池深 20、预算 20、理想选择** | **{pct(or20, N):.2f}%** ({or20}) |")
    print(f"\n> 我上一轮说「K=20 理论上限 6.97%，比 B0 的 8.95% 还低」——**错在把 "
          f"`FC@20(B1)` 当成了 oracle**。池深 20 的 oracle 是 {pct(or20, N):.2f}%，"
          f"高于所有实际基线，说明池内存在可被理想选择器利用的空间。")

    # ---------- 2. 二维表：池深 L × 预算 20 ----------
    print("\n## 2. 二维上界：池深 `L` × 固定预算 `K=20`\n")
    print("| 池深 L | OracleFC@20(U_L) | 占主评测集 | 相对 B0(8.95%) | 相对 B1(6.97%) |")
    print("|---:|---:|---:|---:|---:|")
    for L in SCAN_L:
        n = sum(1 for r in rows if oracle_full(r["gold_ranks"], L, BASES_ALL))
        print(f"| {L} | {n} | **{pct(n, N):.2f}%** | "
              f"{pct(n, N) - pct(b0_20, N):+.2f}pp | {pct(n, N) - pct(b1_20, N):+.2f}pp |")
    print(f"\n> 与 004 报告的 `U_full = 41.56%` 对照：那是 `L = 200` 且并入三基线"
          f"（不含 B3）的口径。下表给出含/不含 B3 的差异。")

    print("\n**含 B3 vs 不含 B3（004 原始构造）**\n")
    print("| 池深 L | 含 B3 | 不含 B3（004 原构造） | 差 |")
    print("|---:|---:|---:|---:|")
    for L in SCAN_L:
        a = sum(1 for r in rows if oracle_full(r["gold_ranks"], L, BASES_ALL))
        b = sum(1 for r in rows if oracle_full(r["gold_ranks"], L, BASES_NO_B3))
        print(f"| {L} | {pct(a, N):.2f}% | {pct(b, N):.2f}% | {pct(a, N)-pct(b, N):+.2f}pp |")
    print("\n> 004 的 `U` 不含 B3，故其 `U_full = 41.56%` 是**偏保守**的口径；"
          "但这不影响「存在空间」的定性结论，只是把上界略微低估。")

    # ---------- 3. A/B/C/D 用正确口径重算 ----------
    print("\n## 3. A/B/C/D 四状态（池深 200、预算 20、含 B3）\n")
    A = B = C = D = 0
    exB = []
    for r in rows:
        uok = oracle_full(r["gold_ranks"], 200, BASES_ALL)
        b0ok = actual_full(r["gold_ranks"], K, "B0")
        if b0ok and uok:
            A += 1
        elif (not b0ok) and uok:
            B += 1
            if len(exB) < 3:
                exB.append((r["iid"], r["n_gold"], r["gold_ranks"]))
        elif b0ok and not uok:
            C += 1
        else:
            D += 1
    print("| 情况 | B0@20 完整覆盖 | 池内可完整覆盖 | 题数 | 占比 |")
    print("|---|---|---|---:|---:|")
    print(f"| A 现有方法已成功 | 是 | 是 | {A} | {pct(A, N):.2f}% |")
    print(f"| **B 潜在改善空间** | 否 | 是 | **{B}** | **{pct(B, N):.2f}%** |")
    print(f"| C 池构造缺陷（应为 0） | 是 | 否 | **{C}** | {pct(C, N):.2f}% |")
    print(f"| D 池内无解 | 否 | 否 | {D} | {pct(D, N):.2f}% |")
    assert A + B + C + D == N
    if C:
        print(f"\n> **C 类 {C} 题**：B0 完整覆盖但池内判否 → 说明 `U` 的构造仍有缺口，"
              f"需检查（含 B3 后应为 0）。")

    # ---------- 4. B 类题的可改善量：需要额外几个名额 ----------
    print("\n## 4. B 类题（潜在改善空间）：理想选择器需要多少名额\n")
    need = []
    for r in rows:
        uok = oracle_full(r["gold_ranks"], 200, BASES_ALL)
        b0ok = actual_full(r["gold_ranks"], K, "B0")
        if (not b0ok) and uok:
            need.append(r["n_gold"])
    c = Counter(need)
    print(f"B 类共 {len(need)} 题。其 `|G|`（理想选择器最少要挑几个）分布：\n")
    print("| `|G|` | 题数 | 占 B 类 |")
    print("|---:|---:|---:|")
    for k in sorted(c):
        print(f"| {k} | {c[k]} | {pct(c[k], len(need)):.1f}% |")
    print(f"\n> **这是关键数字**：B 类的目标数中位 {sorted(need)[len(need)//2] if need else 0}、"
          f"均值 {sum(need)/len(need):.1f}。若绝大多数 B 类题的 `|G|` 远小于 20，"
          f"说明「20 个名额内装下全部目标」在容量上完全可行，瓶颈只在**挑得准不准**。")

    # ---------- 5. 与 004 的 326 对照 ----------
    four = [r for r in rows
            if oracle_full(r["gold_ranks"], 200, BASES_NO_B3)
            and not any(actual_full(r["gold_ranks"], K, b) for b in BASES_ALL)]
    print(f"\n## 5. 与 004「326 道可改善题」对照\n")
    print(f"- 004 定义（`G ⊆ U_{{\\le200}}` 且**四基线都未**在 @20 完整覆盖）：本次复算 **{len(four)}** 题")
    print(f"- 本次 B 类（`G ⊆ U_200` 且 **仅 B0** 未覆盖）：**{B}** 题")
    print(f"- 差 {B - len(four)} 题 = 「B0 未覆盖、但 B1/B2/B3 之一覆盖」的题。"
          f"004 的 326 口径更严（要求四基线全败），故数字更小。**两者不矛盾，是两个问题。**")
    print(f"\n> 对「潜在改善空间」而言，**B 类（{B} 题）才是正确口径**："
          f"它问的是「B0 输了、但池子里有解」，正是候选选择要争的部分。"
          f"004 的 326 回答的是「所有廉价基线都失败、池里有解」，那是更强的要求。")

    # ---------- 6. 结论 ----------
    print("\n## 6. 审计结论\n")
    print("| 用户指出的问题 | 审计结果 |")
    print("|---|---|")
    print(f"| `6.97%`（=FC@20(B1)）不是固定 20 个候选的上界 | **成立**。"
          f"池深 500 的 oracle 是 {pct(sum(1 for r in rows if oracle_full(r['gold_ranks'],500,BASES_ALL)), N):.2f}%，"
          f"远超任何实际基线。 |")
    print(f"| `26.39%` 不是允许重选 20 个时的上界 | **成立**。它是 BM25@200 的实际成绩。"
          f"池深 200 的 oracle 是 {pct(sum(1 for r in rows if oracle_full(r['gold_ranks'],200,BASES_ALL)), N):.2f}%。 |")
    print(f"| `41.56%` 与 `8.95%` 分母不同 | **不成立**（都是 {N} 题）。"
          f"但用全量 2,253 作分母会算错，须写死。 |")
    print(f"| `U` 是各基线前 20 的超集 | **基本成立但有 1 个反例**："
          f"004 的 `U` 不含 B3，`sphinx-doc__sphinx-8719` 被 B3 完整覆盖却 `G ⊄ U`。已在本审计纳入 B3 修正。 |")

    res = {
        "n": N,
        "fc_at_20": {"B0": b0_20, "B1": b1_20, "B2": b2_20, "B3": b3_20,
                     "oracle_L20": or20},
        "oracle_by_L": {str(L): sum(1 for r in rows if oracle_full(r["gold_ranks"], L, BASES_ALL))
                        for L in SCAN_L},
        "oracle_by_L_no_b3": {str(L): sum(1 for r in rows if oracle_full(r["gold_ranks"], L, BASES_NO_B3))
                              for L in SCAN_L},
        "ABCD_L200": {"A": A, "B": B, "C": C, "D": D},
        "B_class_n_gold_dist": dict(sorted(c.items())),
        "four_baseline_improvable": len(four),
        "corrections": {
            "6.97_is_not_oracle": True,
            "26.39_is_not_oracle": True,
            "denominator_mismatch": False,
            "U_missing_B3": True,
        },
    }
    p = os.path.join(args.rundir, "audit004a_oracle.json")
    json.dump(res, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
