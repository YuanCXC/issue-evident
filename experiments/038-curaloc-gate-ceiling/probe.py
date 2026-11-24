"""038 门控的**天花板**：就算门控百分之百准，最多值多少？

## 为什么必须算这个

035 §7.5 测出：全用规则覆盖 202，全用模型 134，最好的真实门控 161。
三次尝试（BM25 分数结构、issue 形式特征、稀有词对接）都没切开。
但「切不开」和「切开了也不值得」是两件事，必须分开判。

本脚本零运行，只用已落盘的三份读数：

| 来源 | 拿到什么 |
|---|---|
| 027 | 模型的完整 `ordered_keys`（它到底覆盖了哪些 gold） |
| 031 | 纯规则函数序 `top_nontest[K]`（规则覆盖了哪些 gold） |
| 035 | 每题 gold 数、规则 `covered` 计数（用作对账断言） |

## 算四个量

1. **并集**：规则 ∪ 模型，两边各自保留自己命中的 gold。这是「两边都跑、结果合并」的天花板。
2. **完美门控的上界**：门控精准地把「规则会漏」的题交给模型，且模型在这些题上命中率不打折。
   等价于并集，但要求每题只能走一条路 —— 用于判断「二选一式门控」值不值。
3. **门控的必要作业面**：规则至少漏掉一个 gold 的题占多少。这是门控**必须**覆盖的范围，
   低于这个比例的所谓「跳过」都是无效节省。
4. **可争取空间 / 现状差距**：并集 − 规则 = 融合真正能拿到的增益。

## 判据（读数之前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 并集 − 规则 < 10 个 gold | **不值得做门控，也不值得做融合**：规则已接近天花板 |
| 2 | 并集 − 规则 ≥ 10 且并集 − 规则 > 现状最好门控 − 规则 | 门控方向对，但问题在「被接管的部分」 |
| 3 | 规则漏 gold 的题 ≥ 90% | 门控无作业面：绝大多数题都需要模型，跳过策略无意义 |

用法：
    py -3.12 experiments/038-curaloc-gate-ceiling/probe.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D027 = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
D031 = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300"
D035 = ROOT / "runs/curaloc-base/035-curaloc-rule-gate/20261118-gate300"
KS = (10, 20, 50, 100, 200)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def keys(iid, pairs):
    return {(iid, a, b) for a, b in map(tuple, pairs)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    d027 = {r["iid"]: r for r in rows(D027 / "rows.jsonl")}
    d031 = {r["iid"]: r for r in rows(D031 / "rows.jsonl")}
    d035 = {r["iid"]: r for r in rows(D035 / "rows.jsonl")}
    iids = sorted(set(d027) & set(d031) & set(d035))
    gold = {iid: keys(iid, d027[iid]["gold"]) for iid in iids}
    total = sum(len(v) for v in gold.values())
    assert total == 372, f"gold 总数 {total} != 372"

    print(f"tasks {len(iids)}  gold {total}")

    # 对账：031 的 top_nontest 在 K=50 的命中应等于 035 的 covered[50] 之和
    check = sum(len(keys(iid, d031[iid]["top_nontest"]["50"]) & gold[iid]) for iid in iids)
    gate = sum(d035[iid]["covered"]["50"] for iid in iids)
    print(f"对账 A1：031@50 {check} vs 035 covered@50 {gate} -> "
          f"{'通过' if check == gate else '失败'}")
    if check != gate:
        raise SystemExit("断言失败，停止")

    print("\n=== 两条序 + 并集（372 个 gold 中的命中数）===")
    print(f"  {'K':>5s}{'规则':>8s}{'模型':>8s}{'并集':>8s}{'互补':>8s}"
          f"{'规则独有':>10s}{'模型独有':>10s}")
    table = {}
    for k in KS:
        rule = {iid: keys(iid, d031[iid]["top_nontest"][str(k)]) & gold[iid] for iid in iids}
        model = {iid: keys(iid, d027[iid]["ordered_keys"][:k]) & gold[iid] for iid in iids}
        r = sum(len(v) for v in rule.values())
        m = sum(len(v) for v in model.values())
        u = sum(len(rule[i] | model[i]) for i in iids)
        r_only = sum(len(rule[i] - model[i]) for i in iids)
        m_only = sum(len(model[i] - rule[i]) for i in iids)
        table[k] = {"rule": r, "model": m, "union": u,
                    "rule_only": r_only, "model_only": m_only}
        print(f"  {k:>5d}{r:>8d}{m:>8d}{u:>8d}{u - max(r, m):>8d}{r_only:>10d}{m_only:>10d}")

    print("\n=== 门控的作业面（规则至少漏一个 gold 的题）===")
    print(f"  {'K':>5s}{'规则全中的题':>14s}{'规则漏的题':>12s}{'漏题占比':>10s}"
          f"{'漏题里模型能补的题':>20s}")
    work = {}
    for k in KS:
        full = 0
        miss = 0
        rescued = 0
        for iid in iids:
            rule = keys(iid, d031[iid]["top_nontest"][str(k)]) & gold[iid]
            model = keys(iid, d027[iid]["ordered_keys"][:k]) & gold[iid]
            if len(rule) == len(gold[iid]):
                full += 1
            else:
                miss += 1
                if model - rule:
                    rescued += 1
        work[k] = {"full": full, "miss": miss,
                   "miss_rate": round(miss / len(iids), 4), "rescued": rescued}
        print(f"  {k:>5d}{full:>14d}{miss:>12d}{miss/len(iids):>10.0%}{rescued:>20d}")

    print("\n=== 判读 ===")
    k50 = table[50]
    gain = k50["union"] - k50["rule"]
    print(f"  规则 @50 = {k50['rule']}，模型 @50 = {k50['model']}，并集 = {k50['union']}")
    print(f"  融合天花板 = 并集 − 规则 = **{gain:+d}** 个 gold")
    print(f"  现状最好真实门控（035 skip25%）= 161，比规则单独 {k50['rule']} 低 "
          f"{161 - k50['rule']:+d}")
    print()
    if gain < 10:
        verdict = "1 不值得：规则已接近天花板，门控与融合都不用做"
    elif gain > 161 - k50["rule"]:
        verdict = "2 方向对，问题在「被接管的部分」，不在门控精度"
    else:
        verdict = "3 增益不足以补偿实现复杂度"
    print(f"  按 §判据序：**{verdict}**")
    print()
    print(f"  门控必须覆盖的题比例 @50：{work[50]['miss_rate']:.0%} "
          f"（{work[50]['miss']}/{len(iids)} 题规则至少漏一个 gold）")
    if work[50]["miss_rate"] >= 0.9:
        print("  → 作业面 ≥ 90%：跳过策略几乎无空间，门控**形状**本身不成立")

    print("\n=== 模型独有的 gold 分布（K=50）===")
    stage = Counter()
    for iid in iids:
        for key in (keys(iid, d027[iid]["ordered_keys"][:50]) & gold[iid]) \
                - (keys(iid, d031[iid]["top_nontest"]["50"]) & gold[iid]):
            stage[key] += 1
    print(f"  模型独有 {sum(stage.values())} 个，涉及 {len(stage)} 个不同 gold")
    bytask = Counter(iid for iid, *_ in stage)
    print(f"  分布在 {len(bytask)} 道题上；"
          f"其中 {sum(1 for v in bytask.values() if v == 1)} 道题只靠它补 1 个")

    out = ROOT / "runs/curaloc-base/038-curaloc-gate-ceiling" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(
        {"tasks": len(iids), "gold": total, "ks": list(KS), "table": table,
         "work": work, "gain_at_50": gain, "verdict": verdict},
        ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}/summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
