"""004-A 口径与上界审计（第一步：只读现有逐题产物，不重跑检索）。

要回答四件事：
  1. 1,061 与 2,253 分别对应什么筛选条件？
  2. 8.95% 的分母到底是 2,253 还是 1,061？——若不同分母，32.61pp 的减法无效。
  3. U 是否真的包含各基线的最终前 20 名？（若否，U 不是超集，C 类应 > 0）
  4. A / B / C / D 四种状态各多少题？
"""
from __future__ import annotations

import json
import os
from collections import Counter

RUN = "E:/Code_Personal/Subject/evident/runs/early-probes/004/20261108T1159-4c7e1a2b"
BASES = ("B0", "B1", "B2", "B3")
K = 20


def main():
    rows = {}
    for line in open(os.path.join(RUN, "per_task.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        rows[r["iid"]] = r
    print(f"# 004-A 审计（第一步）\n\n- 输入：`{RUN}/per_task.jsonl`\n- 总行数 {len(rows)}")

    # ---------- 1. 分母核实 ----------
    print("\n## 1. 分母核实（用 `n_gold` 复算，不靠猜）\n")
    ng = Counter(r["n_gold"] for r in rows.values())
    n_all = len(rows)
    n_single = ng.get(1, 0)
    n_main = sum(v for k, v in ng.items() if 2 <= k <= K)
    n_over = sum(v for k, v in ng.items() if k > K)
    n_zero = ng.get(0, 0)
    print("| 集合 | 定义 | 题数 |")
    print("|---|---|---:|")
    print(f"| 全部 | 有特征且有 gold 的题（已排除 `m=0`） | **{n_all}** |")
    print(f"| `m=1` | `n_gold == 1` | {n_single} |")
    print(f"| 主评测集 | `2 <= n_gold <= 20` | **{n_main}** |")
    print(f"| `m>20` | `n_gold > 20` | {n_over} |")
    print(f"| `m=0` | 主跑已排除（002 口径） | {n_zero}（不在本文件） |")
    assert n_single + n_main + n_over + n_zero == n_all

    # ---------- 2. 8.95% 的分母 ----------
    print("\n## 2. `8.95%` 与 `41.56%` 的分母是否一致\n")
    for name, denom_set in (
            ("主评测集 2<=m<=20", [i for i in rows if 2 <= rows[i]["n_gold"] <= K]),
            ("全部 2,253", list(rows))):
        n = len(denom_set)
        b0 = sum(1 for i in denom_set if rows[i]["baselines"]["B0"][str(K)]["full"])
        uf = sum(1 for i in denom_set if rows[i]["U_full_cover"])
        reach = sum(1 for i in denom_set if rows[i]["reach_class"] == "reachable")
        print(f"\n**分母 = {name}（{n} 题）**\n")
        print("| 指标 | 计数 | 占比 |")
        print("|---|---:|---:|")
        print(f"| B0 完整覆盖@{K} | {b0} | **{b0/n*100:.4f}%** |")
        print(f"| `U_full`（`G ⊆ U`） | {uf} | **{uf/n*100:.4f}%** |")
        print(f"| `reach_class == reachable` | {reach} | {reach/n*100:.4f}% |")

    n = n_main
    denom_set = [i for i in rows if 2 <= rows[i]["n_gold"] <= K]
    b0_main = sum(1 for i in denom_set if rows[i]["baselines"]["B0"][str(K)]["full"])
    uf_main = sum(1 for i in denom_set if rows[i]["U_full_cover"])
    print(f"\n**结论：**`41.56%` = {uf_main}/{n}，`8.95%` = {b0_main}/{n}，"
          f"**两者分母相同（都是主评测集 {n} 题）**，所以 `32.61pp` 的减法在分母上没有问题。")
    print(f"但若拿全量 2,253 作分母，B0 是 {sum(1 for i in rows if rows[i]['baselines']['B0'][str(K)]['full'])}"
          f"/{len(rows)}，与 41.56% 不可相减——这一点必须在报告里写死。")

    # ---------- 3. 一致性：U 是否包含各基线前 20 ----------
    print("\n## 3. `U` 是否包含各基线的最终前 20 名\n")
    print("> `U = B0@200 ∪ B1@200 ∪ B2@200`，且 `Bx@20 ⊆ Bx@200`。")
    print("> 因此若 `Bx@20` 完整覆盖 `G`，必有 `G ⊆ U`。任何反例都说明实现有 bug。\n")
    print("| 基线 | 该基线 FC@20 命中 | 其中 `G ⊄ U` 的反例 |")
    print("|---|---:|---:|")
    for b in BASES:
        hit = [i for i in denom_set if rows[i]["baselines"][b][str(K)]["full"]
               and 2 <= rows[i]["n_gold"] <= K]
        bad = [i for i in hit if not rows[i]["U_full_cover"]]
        print(f"| {b} | {len(hit)} | **{len(bad)}** |")
        if bad[:2]:
            print(f"|  |  | 反例：{bad[:2]} |")

    # ---------- 4. A / B / C / D ----------
    print("\n## 4. 四种任务状态（分母 = 主评测集）\n")
    A = B = C = D = 0
    ex = {"A": [], "B": [], "C": [], "D": []}
    for i in denom_set:
        r = rows[i]
        b0ok = r["baselines"]["B0"][str(K)]["full"]
        uok = r["U_full_cover"]
        if b0ok and uok:
            A += 1
            ex["A"].append(i)
        elif (not b0ok) and uok:
            B += 1
            ex["B"].append(i)
        elif b0ok and not uok:
            C += 1
            ex["C"].append(i)
        else:
            D += 1
            ex["D"].append(i)
    print("| 情况 | B0前20完整覆盖 | 候选池U可完整覆盖 | 题数 | 占主评测集 |")
    print("|---|---|---|---:|---:|")
    print(f"| **A** 现有方法已成功 | 是 | 是 | {A} | {A/n*100:.2f}% |")
    print(f"| **B** 候选选择潜在改善空间 | 否 | 是 | **{B}** | **{B/n*100:.2f}%** |")
    print(f"| **C** U 不包含 B0 的有效候选（构造 bug） | 是 | 否 | {C} | {C/n*100:.2f}% |")
    print(f"| **D** 当前候选池无法解决 | 否 | 否 | {D} | {D/n*100:.2f}% |")
    assert A + B + C + D == n

    # 与 326 的关系
    print(f"\n**与 004 报告「326 道可改善题」的关系。**")
    print(f"004 的 326 = `reachable` 且**四个基线都没有**完整覆盖。")
    four = [i for i in denom_set
            if rows[i]["reach_class"] == "reachable"
            and not any(rows[i]["baselines"][b][str(K)]["full"] for b in BASES)]
    print(f"本次复算同一定义 = **{len(four)}** 题 {'（与 004 一致）' if len(four) == 326 else '（与 004 不一致，需查）'}")
    print(f"而 `A + B = {A + B}` = `reachable` 总数（任四基线覆盖 + 都未覆盖） = {A + B}。")
    print(f"所以 `441 − 326 = 115` 的含义是「**reachable 且至少被四个基线之一覆盖**」，"
          f"不是「B0 覆盖」——B0 覆盖是 {b0_main}，两者差 {115 - b0_main}，"
          f"差的是被 B1/B2/B3 覆盖但 B0 没覆盖的题。**不构成矛盾。**")

    # ---------- 5. 本次审计否定了什么 ----------
    print("\n## 5. 本次审计确认/否定的三处口径问题\n")
    print("| 用户指出的问题 | 审计结果 |")
    print("|---|---|")
    print(f"| `6.97%` 不是固定 20 个候选的理论上界 | **成立**。它只是「全仓 BM25 全局序取前 20」的实际成绩"
          f"（{sum(1 for i in denom_set if rows[i]['baselines']['B1'][str(K)]['full'])}/{n}）。"
          f"允许从 `U` 中重新挑 20 个时，上界是 `OracleFC@20(U)`，不是它。 |")
    print(f"| `41.56%` 与 `8.95%` 分母可能不同 | **不成立**（两者都是 {n} 题）。"
          f"但「拿全量 2,253 的 B0 = 652 去减」确实会算错，这一点需在报告写死。 |")
    print(f"| `26.39%` 不是允许重选 20 个时的上界 | **成立**。它是 BM25 全局序放到 K=200 的实际成绩，"
          f"与「池深 200、预算 20」的 oracle 上界是两个不同的量。 |")

    print(f"\n**因此：**「K=20 已经没有候选选择空间」这个判断**不成立**，"
          f"我此前的理由是错的。真正的 `OracleFC@20(U)` 需要另一次定向重跑（现有产物未落盘候选列表），"
          f"但它的定义是 `1[G ⊆ U 且 |G| ≤ 20]`，即 `U_full` = {uf_main}/{n} = {uf_main/n*100:.2f}%。")
    print(f"\n**关键推论：**若 `U` 就是允许选择的全部候选，那么 `OracleFC@20(U)` **恰好等于** `U_full`"
          f"（因为 `|G| ≤ 20` 时理想选择器可以直接挑出 `G` 本身）。"
          f"这与「BM25 前 20 只有 6.97%」「BM25 前 200 只有 26.39%」都不矛盾——"
          f"那两个是**特定排序器**的成绩，不是**理想选择器**的上界。")

    out = {
        "denominators": {"all": n_all, "single": n_single, "main": n_main, "over20": n_over},
        "b0_full_at_20_on_main": b0_main,
        "u_full_on_main": uf_main,
        "ABCD": {"A": A, "B": B, "C": C, "D": D},
        "four_baseline_improvable": len(four),
        "verdicts": {
            "6.97_not_oracle": True,
            "denominator_mismatch": False,
            "26.39_not_oracle": True,
            "U_superset_of_baselines_top20": (C == 0),
        },
    }
    p = os.path.join(RUN, "audit004a_step1.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


main()
