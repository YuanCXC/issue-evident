"""把 403 归因重写为「可改进层级」分解，替代恒为零的分箱。

核心问题：既然 100% 目标都在索引里、且四路最有利名次中位 555（远超池深 200），
那么「文件可达但函数不可达」到底能不能靠现有四路之外的东西解决？

分三层：
  L1 文件入口层：真实文件在 S0 中的名次 —— 决定它能不能被 B0/B2/B3 覆盖
  L2 函数排序层：该函数在四路里最有利的名次 —— 决定它能否进 U_200
  L3 词面证据层：issue 与该函数是否有任何词面重合 —— 决定「换排序」是否有望

用法：python scratch/levels006.py --rundir runs/early-probes/006-预研/<ts>-attr
"""
import argparse
import json
import os
import statistics as st
from collections import Counter, defaultdict

P_DEFAULT = r"E:/Code_Personal/Subject/evident/runs/early-probes/006-预研/20261108T1555-attr"


def pct(a, b):
    return (a / b * 100) if b else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", default=P_DEFAULT)
    args = ap.parse_args()

    rows = [json.loads(l) for l in
            open(os.path.join(args.rundir, "attr006.jsonl"), encoding="utf-8")]
    items = [it for r in rows for it in r["items"]]
    n = len(items)
    n_task = len(rows)

    print("# 403 道任务的「函数不可达」分层归因\n")
    print(f"- 任务 {n_task}、缺失目标实例 {n}\n")

    # ---------- L1：文件入口层 ----------
    print("## L1 文件入口层：真实文件在 S0 中的名次\n")
    print("> B0/B3 只覆盖 S0 前 10 个文件，B2 覆盖前 50，B1 无文件限制。")
    print("> 若文件排到 S0 50 名之外，它只能靠 B1（全仓函数 BM25）被看到。\n")
    print("| 文件档 | 实例数 | 占缺失 |")
    print("|---|---:|---:|")
    b1_ = sum(1 for it in items if it.get("s0_file_rank") and it["s0_file_rank"] <= 10)
    b2_ = sum(1 for it in items if it.get("s0_file_rank") and 11 <= it["s0_file_rank"] <= 50)
    b3_ = sum(1 for it in items if it.get("s0_file_rank") and it["s0_file_rank"] > 50)
    print(f"| S0 ≤10（B0/B3/B2 都覆盖） | {b1_} | {pct(b1_, n):.2f}% |")
    print(f"| S0 11–50（仅 B2 覆盖） | {b2_} | {pct(b2_, n):.2f}% |")
    print(f"| S0 >50（仅 B1 无文件约束） | {b3_} | {pct(b3_, n):.2f}% |")
    print(f"\n**读法：{pct(b1_, n):.2f}% 的缺失目标，其真实文件已经被 S0 排在前 10。**"
          f"文件入口不是它们的问题。")

    # ---------- L2：函数排序层 ----------
    print("\n## L2 函数排序层：该函数在四路中最有利的名次\n")
    print("> 「最有利名次」= 四路中该函数名次的最小值。若它 >200（池深），"
          "则**任何现有四路在 L=200 都不会收到它**。\n")
    brf = [it["best_route_rank_full"] for it in items]
    print("| 最有利名次 | 实例数 | 占缺失 | 在 L=200 能否进池 |")
    print("|---|---:|---:|---|")
    for lo, hi in [(1, 200), (201, 500), (501, 1000), (1001, 2000), (2001, 5000),
                   (5001, 10 ** 9)]:
        c = sum(1 for x in brf if lo <= x <= hi)
        lab = f"{lo}–{hi}" if hi < 10 ** 9 else f">{lo-1}"
        ok = "✅ 能" if hi <= 200 else "❌ 不能"
        print(f"| {lab} | {c} | {pct(c, n):.2f}% | {ok} |")
    print(f"\n- 最有利名次中位 **{st.median(brf):.0f}**、均值 {st.mean(brf):.0f}")
    print(f"- 需把池深从 200 扩到 **{st.median(brf):.0f}** 才能覆盖一半的缺失目标")

    # 扩池深度敏感性（只报告，不主张）
    print("\n**若要覆盖这些目标，池深需要多大（按最有利名次）**\n")
    print("| 池深 L | 被覆盖的缺失实例 | 占缺失 | 相对 L=200 的增量 |")
    print("|---:|---:|---:|---:|")
    for L in (200, 500, 1000, 2000, 5000):
        c = sum(1 for x in brf if x <= L)
        print(f"| {L} | {c} | {pct(c, n):.2f}% | +{c} |")

    # ---------- L3：词面证据层 ----------
    print("\n## L3 词面证据层：issue 与该函数是否有任何词面重合\n")
    print("> 「名字零重合」= 限定名 token 与 issue 无交集；「正文零重合」= 函数体 token 与 issue 无交集。")
    print("> 两者都零重合 → **换任何静态打分公式都无从下手**，因为输入里没有信号。\n")
    both0 = [it for it in items
             if it.get("name_hit", 0) == 0 and it.get("body_token_hits", 0) == 0]
    name0 = [it for it in items if it.get("name_hit", 0) == 0]
    body0 = [it for it in items if it.get("body_token_hits", 0) == 0]
    print("| 判据 | 实例数 | 占缺失 |")
    print("|---|---:|---:|")
    print(f"| 函数名与 issue 零重合 | {len(name0)} | {pct(len(name0), n):.2f}% |")
    print(f"| 函数体与 issue 零重合 | {len(body0)} | {pct(len(body0), n):.2f}% |")
    print(f"| **两者都零重合** | **{len(both0)}** | **{pct(len(both0), n):.2f}%** |")
    print(f"| 至少一个非零（有词面线索） | {n-len(both0)} | {pct(n-len(both0), n):.2f}% |")

    # ---------- 交叉：文件档 × 最有利名次 × 词面 ----------
    print("\n## 交叉：三层同时看\n")
    print("| 组合 | 实例数 | 占缺失 | 含义 |")
    print("|---|---:|---:|---|")
    def filerank(it):
        r = it.get("s0_file_rank")
        return "S0≤10" if r and r <= 10 else ("S0>10" if r else "缺失")
    combos = Counter()
    for it in items:
        has_lex = not (it.get("name_hit", 0) == 0 and it.get("body_token_hits", 0) == 0)
        deep = it["best_route_rank_full"] > 200
        combos[(filerank(it), "有词面线索" if has_lex else "零词面线索",
                "排名>200" if deep else "排名≤200")] += 1
    meaning = {
        ("S0≤10", "有词面线索", "排名>200"):
            "文件已到、有词面信号但仍排不进 → 排序公式问题，最值得做",
        ("S0≤10", "零词面线索", "排名>200"):
            "文件已到、但输入里没有任何信号 → 必须引入新证据",
        ("S0>10", "有词面线索", "排名>200"):
            "文件入口不足 + 有信号 → 文件级召回问题",
        ("S0>10", "零词面线索", "排名>200"):
            "文件入口不足 + 无信号 → 双重缺口",
    }
    for k, v in combos.most_common():
        print(f"| {' × '.join(k)} | {v} | {pct(v, n):.2f}% | {meaning.get(k, '—')} |")

    # ---------- 汇总落盘 ----------
    out = {
        "n_task": n_task,
        "n_missing_instances": n,
        "L1_file_entry": {"s0_le10": b1_, "s0_11_50": b2_, "s0_gt50": b3_},
        "L2_rank": {
            "median_best_route_rank": st.median(brf),
            "mean_best_route_rank": round(st.mean(brf), 1),
            "le200": sum(1 for x in brf if x <= 200),
            "le500": sum(1 for x in brf if x <= 500),
            "le1000": sum(1 for x in brf if x <= 1000),
            "le2000": sum(1 for x in brf if x <= 2000),
        },
        "L3_lexical": {"name_zero": len(name0), "body_zero": len(body0),
                       "both_zero": len(both0)},
        "cross": {" × ".join(k): v for k, v in combos.items()},
        "bins_note": "原 same_file_competition / should_be_in_pool_but_missing 恒为 0 "
                     "是构造性的：B0/B3 只取 S0 前 10 文件，故名次≤200 者必被收进池。",
    }
    p = os.path.join(args.rundir, "levels006.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
