"""049 的配对检验：逐 gold McNemar 精确检验。

## 为什么必须做配对检验

041 的教训：只写阈值、不写检验，等于自我裁决。

`summary.json` 里已落了逐 gold 位串，故可逐 gold 配对：
「基线命中而新臂不命中」= b，「新臂命中而基线不命中」= c。
McNemar 精确检验：`p = 2 · Σ_{i≤min(b,c)} C(n,i) / 2^n`（n = b + c）。

## 基线的选择

主基线是 `pool`（现状池内顺序）。同时报与 `hybrid_pos` 的比较——
`hybrid_pos` 应当与 `pool` 逐位相同，若不是，说明实现有偏差。

用法：
    py -3.12 experiments/049-curaloc-function-rank/mcnemar.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sign_test(b, c):
    """双侧精确 McNemar。"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def load(run_id):
    path = ROOT / "runs/curaloc-base/049-curaloc-function-rank" / run_id / "summary.json"
    return json.loads(path.read_text(encoding="utf-8"))


def compare(summary, base, alt, k):
    a = summary["arms"][base]["bits"][str(k)]
    b_ = summary["arms"][alt]["bits"][str(k)]
    if len(a) != len(b_):
        raise ValueError(f"位串长度不一致：{base} {len(a)} vs {alt} {len(b_)}")
    b = sum(1 for x, y in zip(a, b_) if x == "1" and y == "0")   # base 有、alt 无
    c = sum(1 for x, y in zip(a, b_) if x == "0" and y == "1")   # alt 有、base 无
    return {"base": base, "alt": alt, "k": k,
            "base_gold": a.count("1"), "alt_gold": b_.count("1"),
            "b": b, "c": c, "net": c - b, "p": sign_test(b, c)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    summary = load(args.run_id)
    arms = [name for name in summary["arms"] if name != "pool"]
    ks = summary["ks"]

    print(f"=== {summary['tasks']} 题 / {summary['gold']} 个 gold ===")
    print(f"  准入 gold {summary['admitted_gold']} / 符号 {summary['admitted_n']}")
    print()

    # 自检：hybrid_pos 必须与 pool 逐位一致（两者都是 AST 序）
    for k in ks:
        a = summary["arms"]["pool"]["bits"][str(k)]
        b_ = summary["arms"]["hybrid_pos"]["bits"][str(k)]
        same = a == b_
        print(f"  自检 @{k:<4d} pool == hybrid_pos ? {same}"
              + ("" if same else f"  差异 {sum(1 for x, y in zip(a, b_) if x != y)} 位"))
    print()

    results = []
    for arm in arms:
        print(f"--- {arm} vs pool ---")
        print(f"  {'K':>5}{'pool':>6}{arm:>12}{'净差':>7}{'base有':>8}{'alt有':>7}{'p':>10}  判定")
        for k in ks:
            row = compare(summary, "pool", arm, k)
            results.append(row)
            verdict = "显著更好" if row["p"] < 0.05 and row["net"] > 0 else (
                "显著更差" if row["p"] < 0.05 and row["net"] < 0 else "不显著")
            print(f"  {k:>5}{row['base_gold']:>6}{row['alt_gold']:>12}"
                  f"{row['net']:>+7}{row['b']:>8}{row['c']:>7}{row['p']:>10.4f}  {verdict}")
        print()

    # 判据核对
    def value(arm, k):
        return summary["arms"][arm][f"gold@{k}"]

    print("=== 判据核对（运行前冻结）===")
    infile_ok = value("infile", 10) >= value("pool", 10) and value("infile", 50) >= value("pool", 50)
    print(f"  判据 2（infile @10 与 @50 都 ≥ pool）："
          f"@10 {value('infile', 10)} vs {value('pool', 10)}，"
          f"@50 {value('infile', 50)} vs {value('pool', 50)} → "
          f"{'成立' if infile_ok else '不成立'}")

    best_new = value("hybrid", 50) - value("pool", 50)
    hybrid_ok = value("hybrid", 10) >= value("pool", 10) and best_new >= 10
    print(f"  判据 3（hybrid @10 不降且 @50 提升 ≥ 10）："
          f"@10 {value('hybrid', 10)} vs {value('pool', 10)}，"
          f"@50 净 {best_new:+d} → {'成立' if hybrid_ok else '不成立'}")

    lex_best = all(value("lexical", k) > max(value("pool", k), value("infile", k),
                                             value("hybrid", k)) for k in ks)
    print(f"  判据 4（lexical 全面最优）：{'成立' if lex_best else '不成立'}")

    all_low = all(value(a, 10) <= value("pool", 10) + 5 for a in arms)
    print(f"  判据 5（所有臂 @10 ≤ pool + 5）：{'成立' if all_low else '不成立'}")

    out = ROOT / "runs/curaloc-base/049-curaloc-function-rank" / args.run_id / "mcnemar.json"
    out.write_text(json.dumps({"tasks": summary["tasks"], "gold": summary["gold"],
                               "rows": results}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
