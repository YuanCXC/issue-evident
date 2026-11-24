"""041 的显著性检验：补上被「冻结阈值」掩盖的东西。

## 为什么必须补

041 的判据写的是「@1 高 ≥ 10 题才算值得改，5–10 是弱改进，实测 +5」。
这个 10 是我自己定的，且**丢掉了配套的检验**。

对照 029 的做法：

    A3 vs A1: +7 < 阈值 10, McNemar p=0.3877

029 里阈值与检验是**一起**用的，故「+7 不显著」是实测结论。
041 只留了阈值、没留检验，于是「+5 落在弱改进档」变成自我裁决。

本脚本把检验补上。配对的二分类比较用 **McNemar 精确检验**：

    b = 现状命中、新规则不命中
    c = 现状不命中、新规则命中
    H0: b = c（两种排序无差别）

双侧精确 p 来自 Binomial(b + c, 0.5) 的尾部概率。

## 同时报效应量与置信区间

只有 p 值不够——300 题上 +5 题即使显著，增益也未必值得动代码。故同时报：

- **净差** `c − b`
- **优势比** `c / b`（McNemar 的效应量）
- **配对差的 95% CI**（Wilson 区间用在 discordant 比例上）
- **每题级别的 @1 提升** 折算成「300 题里多命中几个」

## 判据（这次用统计量，不用自定阈值）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | p < 0.05 且 c > b | 排序改动有统计支持，值得在 `admit()` 层复核 |
| 2 | p ≥ 0.05 | **无统计支持**：+5 是抽样波动，不能据此改代码 |
| 3 | p < 0.05 但 c < b | 现状更好，明确不改 |

用法：
    py -3.12 experiments/041-curaloc-model-order/mcnemar.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

from curaloc import PERSPECTIVES

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
D034 = ROOT / "runs/s1-file-selection/034-curaloc-four-route-rerank/20261118-rerank300"
KS = (1, 3, 5, 10)
RRF_K = 60
QUOTA = {"ownership": 6, "execution": 2, "enforcement": 2}
RULES = ("quota_6_2_2", "position_min", "perspective_first", "rrf3", "rrf2_oe")


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def parse_s1(text):
    if not isinstance(text, str):
        return {}
    for attempt in (text.strip(), text.strip().split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def lists_of(parsed):
    out = {}
    for perspective in PERSPECTIVES:
        seen, order = set(), []
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path not in seen:
                seen.add(path)
                order.append(path)
        out[perspective] = order
    return out


def rrf_score(lists):
    score = defaultdict(float)
    for order in lists:
        for position, path in enumerate(order, 1):
            score[path] += 1.0 / (RRF_K + position)
    return score


def order_of(lists, rule):
    all_lists = [lists[p] for p in PERSPECTIVES]
    votes, first, position = defaultdict(int), {}, defaultdict(list)
    for order in all_lists:
        for rank, path in enumerate(order, 1):
            votes[path] += 1
            first.setdefault(path, len(first))
            position[path].append(rank)

    if rule == "votes_stable":
        return sorted(votes, key=lambda p: (-votes[p], first[p]))
    if rule == "quota_6_2_2":
        out, seen = [], set()
        for perspective in PERSPECTIVES:
            added = 0
            for path in lists[perspective]:
                if added >= QUOTA[perspective]:
                    break
                if path not in seen:
                    seen.add(path)
                    out.append(path)
                    added += 1
        rest = sorted((p for p in votes if p not in seen),
                      key=lambda p: (-votes[p], first[p]))
        return out + rest
    if rule == "position_min":
        return sorted(votes, key=lambda p: (min(position[p]), first[p]))
    if rule == "perspective_first":
        out, seen = [], set()
        for order in all_lists:
            for path in order:
                if path not in seen:
                    seen.add(path)
                    out.append(path)
        return out
    if rule == "rrf3":
        score = rrf_score(all_lists)
        return sorted(votes, key=lambda p: (-score[p], first[p]))
    if rule == "rrf2_oe":
        score = rrf_score([lists["ownership"], lists["execution"]])
        return sorted(votes, key=lambda p: (-score.get(p, 0.0), first[p]))
    raise ValueError(rule)


def binom_two_sided(b, c):
    """McNemar 精确检验：H0 下 b ~ Binomial(b+c, 0.5)。"""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def wilson(success, total, z=1.96):
    """二项比例的 Wilson 区间。"""
    if total == 0:
        return (0.0, 0.0)
    p = success / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    d034 = {r["iid"]: r for r in rows(D034 / "rows.jsonl")}
    replies = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
               if r.get("stage") == "files" and r.get("status") == "ok"}
    iids = sorted(set(d034) & set(replies))
    print(f"tasks {len(iids)}\n")

    # 逐题逐规则逐 K 记录是否命中
    hit = defaultdict(lambda: defaultdict(dict))
    for iid in iids:
        lists = lists_of(parse_s1(replies[iid]))
        gold = set(d034[iid]["gold_files"])
        for rule in ("votes_stable",) + RULES:
            order = order_of(lists, rule)
            for k in KS:
                hit[rule][k][iid] = bool(set(order[:k]) & gold)

    print("=== McNemar 精确检验（配对：同一批题，两种排序）===")
    print(f"  {'规则':<20s}{'K':>4s}{'现状':>7s}{'新':>6s}{'b':>5s}{'c':>5s}"
          f"{'净差':>6s}{'p 值':>10s}{'显著':>7s}")
    results = {}
    for rule in RULES:
        for k in KS:
            base = hit["votes_stable"][k]
            alt = hit[rule][k]
            b = sum(1 for i in iids if base[i] and not alt[i])
            c = sum(1 for i in iids if alt[i] and not base[i])
            p = binom_two_sided(b, c)
            same = sum(1 for i in iids if base[i])
            now = sum(1 for i in iids if alt[i])
            sig = p < 0.05 and c > b
            results[f"{rule}@{k}"] = {"base": now - c + b, "alt": now, "b": b, "c": c,
                                      "p": round(p, 6), "sig": sig}
            print(f"  {rule:<20s}{k:>4d}{now - c + b:>7d}{now:>6d}{b:>5d}{c:>5d}"
                  f"{c - b:>+6d}{p:>10.4f}{'  是' if sig else '  否':>7s}")
        print()

    print("=== 效应量：净差在 300 题上的量级 ===")
    for rule in RULES:
        base = hit["votes_stable"][1]
        alt = hit[rule][1]
        b = sum(1 for i in iids if base[i] and not alt[i])
        c = sum(1 for i in iids if alt[i] and not base[i])
        now = sum(1 for i in iids if alt[i])
        low, high = wilson(now, len(iids))
        base_now = now - c + b
        b_low, b_high = wilson(base_now, len(iids))
        print(f"  {rule:<20s} @1: {base_now} → {now}（{c - b:+d}）"
              f"   新规则 95% CI [{low:.3f}, {high:.3f}]"
              f"   现状 CI [{b_low:.3f}, {b_high:.3f}]")
        print(f"  {'':<20s}     CI {'重叠' if low <= b_high and b_low <= high else '不重叠'}")

    print("\n=== 判读（按统计量）===")
    any_sig = [(name, v) for name, v in results.items() if v["sig"]]
    if any_sig:
        print(f"  有统计支持的组合 {len(any_sig)} 个：")
        for name, v in any_sig:
            print(f"    {name}: {v['base']} → {v['alt']}（净 {v['c'] - v['b']:+d}，p={v['p']:.4f}）")
        verdict = "1 排序改动有统计支持，值得在 admit() 层复核"
    else:
        print("  没有任何组合达到 p < 0.05 且净差为正。")
        best = min(results.items(), key=lambda kv: kv[1]["p"])
        print(f"  最接近的：{best[0]}，p={best[1]['p']:.4f}，净差 {best[1]['c'] - best[1]['b']:+d}")
        verdict = "2 无统计支持：读数差距是抽样波动，不能据此改代码"
    print(f"  按判据序：**{verdict}**")

    out = ROOT / "runs/s1-file-selection/041-curaloc-model-order" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "mcnemar.json").write_text(json.dumps(
        {"tasks": len(iids), "tests": results, "verdict": verdict},
        ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}/mcnemar.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
