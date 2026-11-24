"""033 的显著性检验：六条排序规则里，哪条真的比现状好。

## 为什么要补这一步

033 的 `precheck.py` 只报命中数（@1/@3/@5/@10）。041 的教训是：
**只有差值、没有检验，会把抽样波动当成改进。**

（041 初版就犯过：判据只写自定阈值 10，实际 +5 的 p 值是 0.38。）

故本轮用与 041 相同的 **McNemar 精确检验**判 033 的六条规则。

## 配对关系

同一批 300 题，同一批 S1 回复，只改排序规则，故是严格的配对设计：

    b = 现状（votes_stable）命中、新规则不命中
    c = 现状不命中、新规则命中
    H0: b = c

## 判据

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | p < 0.05 且 c > b | 该规则优于现状，可采用 |
| 2 | p ≥ 0.05 | 无统计支持，差值视为波动 |
| 3 | p < 0.05 且 c < b | 该规则**显著更差**，明确排除 |

用法：
    py -3.12 experiments/033-curaloc-perspective-fusion/mcnemar.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "runs/s1-file-selection/033-curaloc-perspective-fusion"
KS = (1, 3, 5, 10)
RULES = ("votes_rrf", "votes_consumer_lo", "votes_consumer_hi", "rrf3", "quota_6_2_2")
BASE = "votes_stable"


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def binom_two_sided(b, c):
    """McNemar 精确检验：H0 下 b ~ Binomial(b+c, 0.5)。"""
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

    records = list(rows(RUN / args.run_id / "rows.jsonl"))
    iids = [r["iid"] for r in records if r.get("rules")]
    by_iid = {r["iid"]: r for r in records}
    print(f"tasks {len(iids)}\n")

    print("=== McNemar 精确检验（配对：同一批题，两种排序）===")
    print(f"  {'规则':<20s}{'K':>4s}{'现状':>7s}{'新':>6s}{'b':>5s}{'c':>5s}"
          f"{'净差':>6s}{'p 值':>10s}{'显著':>7s}")
    results = {}
    for rule in RULES:
        for k in KS:
            key = str(k)
            base = [bool(by_iid[iid]["rules"][BASE]["file_hit"][key]) for iid in iids]
            alt = [bool(by_iid[iid]["rules"][rule]["file_hit"][key]) for iid in iids]
            b = sum(1 for x, y in zip(base, alt) if x and not y)
            c = sum(1 for x, y in zip(base, alt) if y and not x)
            p = binom_two_sided(b, c)
            now, new = sum(base), sum(alt)
            sig = p < 0.05
            results[f"{rule}@{k}"] = {"base": now, "alt": new, "b": b, "c": c,
                                      "net": c - b, "p": round(p, 6),
                                      "better": sig and c > b, "worse": sig and c < b}
            print(f"  {rule:<20s}{k:>4d}{now:>7d}{new:>6d}{b:>5d}{c:>5d}"
                  f"{c - b:>+6d}{p:>10.4f}"
                  f"{'  更好' if (sig and c > b) else ('  更差' if (sig and c < b) else '  否'):>7s}")
        print()

    print("=== 单视角 ablation 的检验（相对全保留）===")
    print(f"  {'删除的视角':<18s}{'gold_admitted':>15s}{'现状 259':>10s}{'差':>6s}")
    base_admitted = sum(r["rules"][BASE]["gold_admitted"] for r in records
                        if r.get("rules"))
    for drop in ("drop_ownership", "drop_execution", "drop_enforcement"):
        got = sum(r["ablations"][drop]["gold_admitted"] for r in records
                  if r.get("ablations") and drop in r["ablations"])
        if got:
            print(f"  {drop:<18s}{got:>15d}{base_admitted:>10d}{got - base_admitted:>+6d}")

    print("\n=== 判读 ===")
    better = [(n, v) for n, v in results.items() if v["better"]]
    worse = [(n, v) for n, v in results.items() if v["worse"]]
    if better:
        print(f"  显著优于现状（{len(better)} 个）：")
        for name, v in better:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['net']:+d}，p={v['p']:.4f}）")
    if worse:
        print(f"  显著差于现状（{len(worse)} 个）：")
        for name, v in worse:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['net']:+d}，p={v['p']:.4f}）")
    if not better and not worse:
        print("  没有任何规则显著好于或差于现状。")

    out = RUN / args.run_id / "mcnemar.json"
    out.write_text(json.dumps({"tasks": len(iids), "tests": results},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
