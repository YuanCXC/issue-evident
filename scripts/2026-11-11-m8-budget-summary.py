# -*- coding: utf-8 -*-
"""预算对照实验的汇总与判据判定。

判据（运行前写死，见 scripts/2026-11-11-m8-budget-arms.py 的 docstring）：
  P-1  gold 召回单调不减（K 增大不下降）         否则判「测量故障」
  P-2  A15 − B15 ≤ 3pp（模型 start 无独立贡献）   否则改判「模型有贡献」
  P-3  A15 − A6 ≥ +8pp                          否则判「闭环破坏系统优势」
  P-4  每题必须记录 model_pick / system_fill 计数

用法：
  python scripts/2026-11-11-m8-budget-summary.py --run <dir>
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E          # noqa: E402
import pool as P0             # noqa: E402

SEED = 20261112
BOOT = 1000


def mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n) * 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    a = ap.parse_args()

    rows = [json.loads(l) for l in
            (Path(a.run) / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    ok = [r for r in rows if r.get("status") == "ok"]
    print("记录 %d 条（ok %d）" % (len(rows), len(ok)))

    by = collections.defaultdict(list)
    for r in ok:
        by[r["budget"]].append(r)
    ks = sorted(by)
    print("预算档位：%s" % ks)
    print()

    # ---- P-4 字段完整性 ----
    miss = [r for r in ok if "n_model_pick" not in r or "n_system_fill" not in r]
    p4 = "PASS" if not miss else "FAIL（缺 %d 条）" % len(miss)

    # ---- 主表 ----
    print("=" * 78)
    print("一、预算与召回")
    print("=" * 78)
    print("%-6s %6s %8s %8s %10s %12s" % ("K", "题数", "gold", "命中", "Recall", "相对 K=min"))
    base = None
    for K in ks:
        rs = by[K]
        tg = sum(r["n_gold"] for r in rs)
        hit = sum(r["n_hit"] for r in rs)
        rate = hit / tg if tg else 0
        if base is None:
            base = rate
        print("%-6d %6d %8d %8d %9.2f%% %+11.2fpp"
              % (K, len(rs), tg, hit, 100 * rate, 100 * (rate - base)))

    # ---- P-1 单调性 ----
    bad = []
    for i in range(1, len(ks)):
        a_ = sum(r["n_hit"] for r in by[ks[i - 1]]) / max(1, sum(r["n_gold"] for r in by[ks[i - 1]]))
        b_ = sum(r["n_hit"] for r in by[ks[i]]) / max(1, sum(r["n_gold"] for r in by[ks[i]]))
        if b_ < a_ - 1e-9:
            bad.append((ks[i - 1], ks[i], 100 * a_, 100 * b_))
    p1 = "PASS" if not bad else "FAIL %s" % bad

    # ---- 逐题配对（同一 iid 跨预算）----
    per = collections.defaultdict(dict)
    for r in ok:
        per[r["iid"]][r["budget"]] = r["n_hit"]
    common = [i for i in per if all(k in per[i] for k in ks)]
    print()
    print("=" * 78)
    print("二、逐题配对（%d 题在全部预算上都有读数）" % len(common))
    print("=" * 78)
    for i in range(1, len(ks)):
        x, y = ks[i - 1], ks[i]
        w = sum(1 for t in common if per[t][y] > per[t][x])
        l = sum(1 for t in common if per[t][y] < per[t][x])
        print("  K=%-3d -> %-3d：%2d 赢 / %2d 输 / %2d 平，McNemar p=%.4f"
              % (x, y, w, l, len(common) - w - l, mcnemar(w, l)))

    # ---- P-3 ----
    lo, hi = ks[0], ks[-1]
    r_lo = sum(per[t][lo] for t in common) / max(1, sum(
        1 for t in common for _ in range(1)))
    num_lo = sum(per[t][lo] for t in common)
    num_hi = sum(per[t][hi] for t in common)
    den = sum(by[lo][0]["n_gold"] for _ in [0]) if False else None
    # 分母用同一批题
    denom = sum(next(r for r in by[lo] if r["iid"] == t)["n_gold"] for t in common)
    delta = 100 * (num_hi - num_lo) / denom if denom else 0
    p3 = "PASS" if delta >= 8.0 else "FAIL（%+.2fpp < +8pp）" % delta
    print()
    print("P-3  K=%d -> K=%d：%+.2fpp（分母 %d）" % (lo, hi, delta, denom))

    # ---- 系统/模型贡献 ----
    print()
    print("=" * 78)
    print("三、系统 / 模型贡献拆分")
    print("=" * 78)
    for K in ks:
        rs = by[K]
        nm = sum(r["n_model_pick"] for r in rs)
        ns = sum(r["n_system_fill"] for r in rs)
        print("  K=%-3d：模型选 %d 次、系统补 %d 次（系统占 %.1f%%）"
              % (K, nm, ns, 100 * ns / max(1, nm + ns)))

    print()
    print("=" * 78)
    print("四、判据")
    print("=" * 78)
    print("  P-1 单调性            %s" % p1)
    print("  P-3 A%d − A%d ≥ +8pp   %s" % (hi, lo, p3))
    print("  P-4 字段完整          %s" % p4)
    print("  P-2 需 B15 臂，本批未跑：%s"
          % ("见 separate run" if not any("B" in str(r.get("arm")) for r in rows) else "见下"))


if __name__ == "__main__":
    main()
