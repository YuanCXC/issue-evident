#!/usr/bin/env python
"""A2 名额分配 vs 免费基线：离线可达性判定（零 API 调用）。

用途
----
判定「问题约束驱动决策」（A2）的落点——名额分配——是否相对免费基线有净收益。
结论（2026-11-08）：**没有**。分配上界 21.28% 低于最强免费在线方法 FF10 的 24.74%。

两个必须分开的空间
------------------
分配空间  文件集合已定、文件内顺序不动，只决定每个文件给几个名额。
            gold 在文件内名次为 r ⇒ 必须给该文件 ≥ r 个名额才命中。
重排空间  允许改变文件内顺序，把 gold 提到文件内第 1。
            76.19% 这个常被引用的数属于重排空间，不是分配空间。

口径
----
只在 S0 前 10 个文件之间分配 10 个输出名额（免费信息，真实系统可得）。
file_rank > 10 的 gold 一律不可达。

  U_rank    只用 S0 名次，穷举最优固定排布         21.28%
  U_oracle  已知哪个文件含 gold，在此前提下最优分配  49.65%
  FG10      已知 gold 文件、文件内按原分数取前 10    66.93%（不限名次，故不可比）

数据源
------
runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl（per_gf 的 file_rank / in_file_rank）
data/处理数据/公开基准/swebenchlitevalidated.json
主实验集：SWE-bench Lite 300 中 m>=2 的 63 道多目标题（141 个 gold 函数）。

用法
----
    python scripts/2026-11-08-a2-allocation-ceiling.py
"""
from __future__ import annotations

import collections
import itertools
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XCHECK = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
LITE = ROOT / "data/处理数据/公开基准/swebenchlitevalidated.json"
BUDGET = 10          # 输出名额（函数数）
N_FILES = 10         # S0 前 10 个文件


def load():
    lite = set(json.loads(LITE.read_text(encoding="utf-8"))["instance_ids"])
    rows = []
    with XCHECK.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["iid"] not in lite:
                continue
            gs = [g for g in (d.get("per_gf") or []) if g.get("global_rank") is not None]
            if len(gs) >= 2:
                rows.append({"iid": d["iid"], "gfs": gs,
                             "hit10": d.get("hit10") or {},
                             "fc10": d.get("fc10") or {}})
    return rows


def gold_by_file(d):
    """file_rank -> [in_file_rank,...]，仅 file_rank<=10。"""
    by = collections.defaultdict(list)
    for g in d["gfs"]:
        fr = g.get("file_rank")
        if fr is not None and fr <= N_FILES and g.get("in_file_rank") is not None:
            by[fr].append(g["in_file_rank"])
    return by


def hits(d, quota):
    return sum(sum(1 for r in rs if r <= quota.get(fr, 0))
               for fr, rs in gold_by_file(d).items())


def best_allocation(d):
    """已知含 gold 文件集合时的最优名额分配（文件内顺序不动）。"""
    by = gold_by_file(d)
    files = sorted(by)
    if not files:
        return 0
    best = 0
    ranges = [range(0, min(BUDGET, max(by[fr])) + 1) for fr in files]
    for combo in itertools.product(*ranges):
        if sum(combo) > BUDGET:
            continue
        best = max(best, sum(sum(1 for r in by[fr] if r <= c)
                             for fr, c in zip(files, combo)))
    return best


def main() -> int:
    rows = load()
    n_gold = sum(len(d["gfs"]) for d in rows)
    print(f"多目标 {len(rows)} 题 / {n_gold} gold\n")

    # ---- 分配空间：穷举固定排布（只用 S0 名次） ----
    plans = []
    for a in range(1, N_FILES + 1):
        for b in range(1, BUDGET // a + 1):
            plans.append([(i, b) for i in range(1, a + 1)])
    for k1 in range(1, BUDGET + 1):
        for k2 in range(0, k1 + 1):
            for k3 in range(0, k2 + 1):
                if 0 < k1 + k2 + k3 <= BUDGET:
                    plans.append([(1, k1), (2, k2), (3, k3)])
    plans.append([(1, BUDGET)])

    best_plan, best_r = None, -1
    for plan in plans:
        q = dict(plan)
        r = sum(hits(d, q) for d in rows) / n_gold
        if r > best_r:
            best_r, best_plan = r, plan
    print("=" * 78)
    print("分配空间（文件内顺序不动，只在 top-10 文件间分 10 个名额）")
    print("=" * 78)
    for name, plan in (("每文件 1 个", [(i, 1) for i in range(1, 11)]),
                       ("第 1 个文件给满（FF10 等价）", [(1, BUDGET)]),
                       ("前 3 个 4/3/3", [(1, 4), (2, 3), (3, 3)])):
        r = sum(hits(d, dict(plan)) for d in rows) / n_gold
        print(f"  {name:<30s} {r:7.2%}")
    print(f"  {'U_rank 最优 ' + str(best_plan):<30s} {best_r:7.2%}")

    u_oracle = sum(best_allocation(d) for d in rows) / n_gold
    print(f"  {'U_oracle（已知 gold 文件）':<30s} {u_oracle:7.2%}")
    print(f"\n  位置信息的价值 {(u_oracle - best_r) * 100:+.1f}pp")

    # ---- 对照实测基线 ----
    print("\n" + "=" * 78)
    print("对照组（实测，来自 runs/007）")
    print("=" * 78)
    def real(k):
        return statistics.mean([(d["hit10"].get(k, 0) / len(d["gfs"])) for d in rows])
    def realfc(k):
        return sum(1 for d in rows if d["fc10"].get(k)) / len(rows)
    for k in ("G", "F10", "FF10"):
        print(f"  {k:<8s} 召回@10 {real(k):7.2%}  完整覆盖@10 {realfc(k):7.2%}")

    # ---- 判定 ----
    free_best = max(real("G"), real("F10"), real("FF10"))
    print("\n" + "=" * 78)
    print("判定")
    print("=" * 78)
    print(f"  免费族最强实测      {free_best:7.2%}")
    print(f"  U_rank（分配上界）  {best_r:7.2%}")
    print(f"  U_oracle            {u_oracle:7.2%}")
    if best_r <= free_best:
        print(f"\n  ✗ 分配上界 {best_r:.2%} <= 免费基线 {free_best:.2%}")
        print(f"    ⇒ 名额分配不是杠杆，A2 在此落点无净收益，应停止。")
        print(f"    ⇒ 有空间的 {u_oracle:.2%} 要求「从 top-10 文件挑出含 gold 的那一个」，")
        print(f"       即文件级 10 选 1 判别，与 CuraLoc S1 重叠，不是 A2 的定义域。")
    else:
        print(f"\n  ✓ 分配上界 {best_r:.2%} > 免费基线 {free_best:.2%}，"
              f"差 {(best_r - free_best) * 100:+.1f}pp")
    return 0


if __name__ == "__main__":
    sys.exit(main())
