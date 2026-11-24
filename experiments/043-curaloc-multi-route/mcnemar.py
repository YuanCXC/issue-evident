"""043 的统计检验：哪条多路融合真的优于四路。

## 为什么单独一个脚本

043 的 `precheck.py` 只出命中数。041 的教训：**只有差值、没有检验，
会把抽样波动当成改进**（041 初版判据只写自定阈值 10，实际 +5 的 p 是 0.38）。

## 两套检验

### 1. gold 层 McNemar（逐 gold 配对）

主指标是 `gold_admitted`（372 个 gold）。对每个 gold：

    b = 四路命中、新臂不命中
    c = 四路不命中、新臂命中
    H0: b = c

这是**真正的配对设计**（同一批 300 题、同一批 S1 回复、同一套 `admit()`）。

### 2. 题层 McNemar（逐题的文件命中）

文件层 @1/@3/@5/@10 是二分类（该题 gold 文件是否在前 K），同样可配对检验。

## 判据（不用自定阈值）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | gold 层 p < 0.05 且 c > b | 该臂显著优于四路 |
| 2 | gold 层 p < 0.05 且 c < b | 显著更差，排除 |
| 3 | gold 层 p ≥ 0.05 | 无统计支持 |

用法：
    py -3.12 experiments/043-curaloc-multi-route/mcnemar.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "runs/s1-file-selection/043-curaloc-multi-route"
KS = (1, 3, 5, 10)
BASE = "M0_four"
ARMS = ("M1_nom_union", "M2_nom_three", "M3_nom_votes", "M4_nom_ownership",
        "M5_nom_oe", "M6_four_short", "M7_two_four_two_nom", "M8_nom_front")


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def binom_two_sided(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    records = [r for r in rows(RUN / args.run_id / "rows.jsonl") if r.get("hits")]
    print(f"tasks {len(records)}")
    total = sum(len(r["gold_keys"]) for r in records)
    print(f"gold {total}\n")

    # ---- 1. gold 层 ----
    print("=== gold 层 McNemar（配对：同一批 gold）===")
    print(f"  {'arm':<22s}{'四路':>6s}{'新':>5s}{'b':>5s}{'c':>5s}{'净差':>6s}{'p':>10s}{'结论':>8s}")
    gold_results = {}
    for arm in ARMS:
        b = c = base_n = alt_n = 0
        for r in records:
            base = {tuple(x) for x in r["hits"][BASE]}
            alt = {tuple(x) for x in r["hits"][arm]}
            base_n += len(base)
            alt_n += len(alt)
            b += len(base - alt)
            c += len(alt - base)
        p = binom_two_sided(b, c)
        better = p < 0.05 and c > b
        worse = p < 0.05 and c < b
        gold_results[arm] = {"base": base_n, "alt": alt_n, "b": b, "c": c,
                             "net": c - b, "p": round(p, 6),
                             "better": better, "worse": worse}
        print(f"  {arm:<22s}{base_n:>6d}{alt_n:>5d}{b:>5d}{c:>5d}{c - b:>+6d}"
              f"{p:>10.4f}{'  更好' if better else ('  更差' if worse else '  否'):>8s}")

    # ---- 2. 题层 ----
    print("\n=== 题层 McNemar（配对：同一批题，文件是否在前 K）===")
    print(f"  {'arm':<22s}{'K':>4s}{'四路':>7s}{'新':>5s}{'b':>5s}{'c':>5s}{'净差':>6s}{'p':>10s}{'结论':>8s}")
    file_results = {}
    for arm in ARMS:
        for k in KS:
            key = str(k)
            base = [bool(r["arms"][BASE]["file_hit"][key]) for r in records]
            alt = [bool(r["arms"][arm]["file_hit"][key]) for r in records]
            b = sum(1 for x, y in zip(base, alt) if x and not y)
            c = sum(1 for x, y in zip(base, alt) if y and not x)
            p = binom_two_sided(b, c)
            better = p < 0.05 and c > b
            worse = p < 0.05 and c < b
            file_results[f"{arm}@{k}"] = {"base": sum(base), "alt": sum(alt),
                                          "b": b, "c": c, "net": c - b,
                                          "p": round(p, 6), "better": better,
                                          "worse": worse}
            print(f"  {arm:<22s}{k:>4d}{sum(base):>7d}{sum(alt):>5d}{b:>5d}{c:>5d}"
                  f"{c - b:>+6d}{p:>10.4f}"
                  f"{'  更好' if better else ('  更差' if worse else '  否'):>8s}")
        print()

    print("=== 判读 ===")
    gb = [(n, v) for n, v in gold_results.items() if v["better"]]
    gw = [(n, v) for n, v in gold_results.items() if v["worse"]]
    if gb:
        print(f"  gold 层显著优于四路（{len(gb)} 个）：")
        for name, v in gb:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['net']:+d}，p={v['p']:.4f}）")
    if gw:
        print(f"  gold 层显著差于四路（{len(gw)} 个）：")
        for name, v in gw:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['net']:+d}，p={v['p']:.4f}）")
    if not gb and not gw:
        print("  gold 层没有任何臂显著优于或差于四路。")

    fb = [(n, v) for n, v in file_results.items() if v["better"]]
    if fb:
        print(f"\n  题层显著更好（{len(fb)} 个）：")
        for name, v in fb:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['net']:+d}，p={v['p']:.4f}）")

    out = RUN / args.run_id / "mcnemar.json"
    out.write_text(json.dumps({"tasks": len(records), "gold": total,
                               "gold_level": gold_results, "file_level": file_results},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
