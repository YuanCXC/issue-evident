"""047 分析：六种拼法的等块预算配对检验。

## 为什么必须配对

047 的 `probe.py` 只落逐题 `gold@K`。六条臂在每个 K 上都有数，
**只报最高分等于在 24 个格子上挑噪声**。故逐 K 做 McNemar：

- 配对单位是**题**（同题、同 K、同 `admit()`，只有拼法不同）
- `b` = `poll` 命中更多（或相等）；`c` = 该臂命中更多
- 用**题级命中率**而不是 gold 级：`gold@K` 是计数，不是 0/1

题级计数不是 0/1，McNemar 要求二分。故用**符号检验**（sign test）：
只统计方向不一致的题（`alt > poll` 记 c，`alt < poll` 记 b），
等价于 McNemar 的精确形式。

用法：
    py -3.12 experiments/047-curaloc-stage-payoff/analyse.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KS = (10, 20, 50, 100, 200)
ARMS = ("poll", "pool", "rrf60", "rrf10", "interleave", "poll_then_pool")


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def sign_test(b, c):
    """双侧精确符号检验 = McNemar 精确形式。"""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def fmt_p(p):
    return "<0.0001" if p < 0.0001 else f"{p:.4f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/047-curaloc-stage-payoff" / args.run_id
    records = [r for r in rows(out / "rows.jsonl") if "orders" in r]
    print(f"tasks {len(records)}  gold {sum(len(r['gold']) for r in records)}")

    # A. T 的兑現率
    new = sum(r["new_gold_T5"] for r in records)
    in_poll = sum(r["new_gold_in_poll"] for r in records)
    in_100 = sum(r["new_gold_in_poll100"] for r in records)
    print()
    print("=== A. T=3→5 的兑现 ===")
    print(f"  新增 gold {new}")
    print(f"  在现状读序里出现 {in_poll}（{in_poll / max(1, new) * 100:.1f}%）")
    print(f"  在前 100 块内 {in_100}（{in_100 / max(1, new) * 100:.1f}%）")

    # B. 六臂逐 K 配对
    print()
    print("=== B. 六臂逐 K（题级符号检验 vs poll）===")
    print(f"  {'臂':>16s}{'K':>5s}{'该臂':>7s}{'poll':>7s}{'净':>6s}{'胜':>5s}{'负':>5s}{'p':>10s}")
    stats = {}
    for arm in ARMS[1:]:
        for k in KS:
            b = c = 0
            ta = tp = 0
            for r in records:
                a = r["orders"][arm][f"gold@{k}"]
                p = r["orders"]["poll"][f"gold@{k}"]
                ta += a
                tp += p
                if a > p:
                    c += 1
                elif a < p:
                    b += 1
            p_value = sign_test(b, c)
            stats[f"{arm}|{k}"] = {"alt": ta, "poll": tp, "win": c, "lose": b,
                                   "p": p_value}
            print(f"  {arm:>16s}{k:>5d}{ta:>7d}{tp:>7d}{ta - tp:>+6d}"
                  f"{c:>5d}{b:>5d}{fmt_p(p_value):>10s}")

    # C. 交错深度分布
    print()
    print("=== C. 轮询的交错深度（这决定了 sequential 是否必然等价）===")
    for key in ("starts", "starts_with_neighbors", "max_neighbors"):
        vals = sorted(r["order_cover"][key] for r in records)
        n = len(vals)
        print(f"  {key:24s} min {vals[0]:3d}  p25 {vals[n // 4]:3d}  "
              f"med {vals[n // 2]:3d}  p75 {vals[3 * n // 4]:3d}  max {vals[-1]:4d}")
    # 只有一个起点有邻居的题数 → 这些题上轮询与顺序拼接必然等价
    only_one = sum(1 for r in records if r["order_cover"]["starts_with_neighbors"] <= 1)
    print(f"  「≤1 个起点有邻居」的题：{only_one}/{len(records)}"
          f"（{only_one / len(records) * 100:.1f}%）→ 这些题上两法必然同序")

    # 判据
    print()
    print("=== 判定 ===")
    cands = []
    for arm in ARMS[1:]:
        k20 = stats.get(f"{arm}|20", {})
        k50 = stats.get(f"{arm}|50", {})
        if (k20.get("p", 1) < 0.05 and k20.get("alt", 0) > k20.get("poll", 0)
                and k50.get("p", 1) < 0.05 and k50.get("alt", 0) > k50.get("poll", 0)):
            cands.append(arm)
    print(f"  判据 3（K=20 与 K=50 都优且 p<0.05）：{cands or '无'}")
    if cands:
        best = max(cands, key=lambda a: stats[f"{a}|20"]["alt"])
        print(f"  最强臂 {best}：@20 {stats[f'{best}|20']['alt']} vs poll "
              f"{stats[f'{best}|20']['poll']}，@50 {stats[f'{best}|50']['alt']} vs "
              f"{stats[f'{best}|50']['poll']}")
    print(f"  判据 2（兑現率 <50%）：{in_poll / max(1, new) * 100:.1f}% → "
          f"{'只是扩大池子，不采纳' if in_poll / max(1, new) < 0.5 else '可采纳'}")
    print(f"  判据 5（≤1 个起点有邻居）：{only_one}/{len(records)} → "
          f"{'轮询结构性冗余，可删' if only_one > len(records) * 0.5 else '保留'}")

    payload = {
        "tasks": len(records),
        "gold": sum(len(r["gold"]) for r in records),
        "T5_new_gold": new, "T5_in_poll": in_poll, "T5_in_poll100": in_100,
        "pairwise": stats,
        "starts_with_neighbors_le1": only_one,
        "merge_candidates": cands,
    }
    (out / "analysis.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n已写 {(out / 'analysis.json').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
