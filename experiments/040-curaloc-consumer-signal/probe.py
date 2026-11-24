"""040 白拿的改进：S1 的 `consumer` 字段存了却从不进排序，它值不值得用？

## 事实（已核实）

`curaloc.py:343-368` 的 `ranked_files()`：

    paths = sorted(evidence, key=lambda path: -len(evidence[path]))[:15]

只按**票数**排。而同一条投票里模型还给了两个字段：

| 字段 | 填充率 | 现状 |
|---|---:|---|
| `path` | 100% | 唯一被使用的字段 |
| `consumer` | **99.98%**（8282/8284） | 存进 `evidence`，**从未参与排序** |
| `reason` | 100% | 存进 `evidence`，**从未参与排序** |

`consumer` 的语义在提示词里是明确的：
`0 = defines shared behavior`，`1 = uses shared behavior`。
CuraLoc 自己在 S2 里把「defines behavior」当作**最重要的角色**（`ROLE` 里的
`behavior_definer`），但 S1 排序时把这个信号丢了。

## 本脚本零运行，只回答一个问题

**`consumer` 对「这个文件是不是 gold」有没有区分力？**

如果有，用它做同票 tie-break 是白拿的改进；如果没有，就不该动排序，
省下一次 65 分钟的重跑。

## 四个量

1. **`gold_consumer` vs `other_consumer`**：被提名的文件里，gold 文件的
   consumer 中位数与其余文件的差。
2. **同票组内的区分力**：票数相同的文件是 tie-break 唯一能动的对象。
   只在「票数相同」的组内比较 gold 与其余的 consumer，才能量出**白拿部分**。
3. **`reason` 的词面**：reason 里是否含 `defines`/`implements` 等「定义」语义。
4. **tie-break 的实际翻转量**：把同票组按 consumer 升序重排，top-15 名单变化多少、
   gold 文件的名次改善多少。

## 判据（读数之前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 同票组内 gold 的 consumer 中位数比其余低 ≥ 0.10 | 有区分力，值得做 tie-break |
| 2 | 差 0.05–0.10 | 弱，做，但别期待 |
| 3 | < 0.05 | 无区分力，**不做**，省一次重跑 |
| 4 | tie-break 后 top-15 名单变化 < 5% 的题 | 即使有区分力也动不了排序 |

用法：
    py -3.12 experiments/040-curaloc-consumer-signal/probe.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

from curaloc import PERSPECTIVES

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
D034 = ROOT / "runs/s1-file-selection/034-curaloc-four-route-rerank/20261118-rerank300"
DEFINE_WORDS = ("defin", "implement", "declar", "enforc", "responsible",
                "owns", "controls", "specif", "govern")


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


def votes_of(parsed):
    """{path: {"consumer": [...], "reason": [...], "perspective": [...]}}，按视角顺序。"""
    votes = {}
    for perspective in PERSPECTIVES:
        seen = set()
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            entry = votes.setdefault(path, {"consumer": [], "reason": [], "perspective": []})
            consumer = vote.get("consumer")
            if isinstance(consumer, (int, float)) and not isinstance(consumer, bool):
                entry["consumer"].append(max(0.0, min(1.0, consumer)))
            entry["reason"].append(str(vote.get("reason") or ""))
            if path not in seen:
                seen.add(path)
                entry["perspective"].append(perspective)
    return votes


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    d034 = {r["iid"]: r for r in rows(D034 / "rows.jsonl")}
    replies = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
               if r.get("stage") == "files" and r.get("status") == "ok"}
    iids = sorted(set(d034) & set(replies))
    print(f"tasks {len(iids)}")

    gold_consumers, other_consumers = [], []
    tie_gold, tie_other = [], []
    tie_tasks = 0
    flips = []
    reason_define_gold = reason_define_other = 0
    reason_total_gold = reason_total_other = 0
    per_task = []

    for iid in iids:
        parsed = parse_s1(replies[iid])
        votes = votes_of(parsed)
        if not votes:
            continue
        gold_files = set(d034[iid]["gold_files"])
        for path, entry in votes.items():
            low = min(entry["consumer"]) if entry["consumer"] else None
            if low is None:
                continue
            if path in gold_files:
                gold_consumers.append(low)
            else:
                other_consumers.append(low)

        # 同票组内的区分力（tie-break 唯一能动的地方）
        by_count = defaultdict(list)
        for path, entry in votes.items():
            by_count[len(entry["perspective"])].append(path)
        tied_gold, tied_other = [], []
        for count, paths in by_count.items():
            if len(paths) < 2:
                continue
            for path in paths:
                entry = votes[path]
                if not entry["consumer"]:
                    continue
                value = min(entry["consumer"])
                (tied_gold if path in gold_files else tied_other).append(value)
        if tied_gold or tied_other:
            tie_tasks += 1
        tie_gold.extend(tied_gold)
        tie_other.extend(tied_other)

        # reason 词面：是否含「定义」语义
        for path, entry in votes.items():
            text = " ".join(entry["reason"]).lower()
            hit = any(word in text for word in DEFINE_WORDS)
            if path in gold_files:
                reason_total_gold += 1
                reason_define_gold += hit
            else:
                reason_total_other += 1
                reason_define_other += hit

        # tie-break 翻转量：现状 stable 序 vs 同票内按 consumer 升序
        order = sorted(votes, key=lambda p: (-len(votes[p]["perspective"]),
                                             list(votes).index(p)))
        order_c = sorted(votes, key=lambda p: (
            -len(votes[p]["perspective"]),
            min(votes[p]["consumer"]) if votes[p]["consumer"] else 0.5,
            list(votes).index(p)))
        head, head_c = order[:15], order_c[:15]
        changed = len(set(head) ^ set(head_c)) // 2
        gain = sum(1 for p in head_c if p in gold_files) - sum(1 for p in head if p in gold_files)

        def best_rank(seq):
            ranks = [i + 1 for i, p in enumerate(seq) if p in gold_files]
            return min(ranks) if ranks else None

        per_task.append({"iid": iid, "changed": changed,
                         "gold_gain": gain,
                         "rank_before": best_rank(order),
                         "rank_after": best_rank(order_c)})
        flips.append(changed)

    def stat(label, gold, other):
        g, o = median(gold), median(other)
        print(f"  {label:<22s} gold n={len(gold):5d} 中位 {g if g is None else f'{g:.3f}'}"
              f"   其余 n={len(other):5d} 中位 {o if o is None else f'{o:.3f}'}"
              f"   差 {(g - o) if (g is not None and o is not None) else float('nan'):+.3f}")

    print("\n=== 1. consumer 的区分力（越小 = 越像「定义行为」）===")
    stat("全部被提名文件", gold_consumers, other_consumers)
    stat("仅同票组内（可白拿）", tie_gold, tie_other)

    print("\n=== 2. reason 是否含「定义」语义 ===")
    g_rate = reason_define_gold / max(1, reason_total_gold)
    o_rate = reason_define_other / max(1, reason_total_other)
    print(f"  gold   {reason_define_gold}/{reason_total_gold} = {g_rate:.1%}")
    print(f"  其余   {reason_define_other}/{reason_total_other} = {o_rate:.1%}")
    print(f"  差     {(g_rate - o_rate) * 100:+.1f}pp")

    print("\n=== 3. tie-break 能翻转多少 ===")
    changed_tasks = sum(1 for t in per_task if t["changed"])
    print(f"  top-15 名单发生变化的题：{changed_tasks}/{len(per_task)} "
          f"= {changed_tasks / max(1, len(per_task)):.1%}")
    print(f"  每题平均变化文件数：{sum(flips) / max(1, len(flips)):.2f}")
    gains = Counter(t["gold_gain"] for t in per_task)
    print(f"  gold 数变化分布：{dict(sorted(gains.items()))}")
    before = sum(1 for t in per_task if t["rank_before"] is not None)
    after = sum(1 for t in per_task if t["rank_after"] is not None)
    print(f"  最佳 gold 名次可算的题：改前 {before}，改后 {after}")
    improved = sum(1 for t in per_task
                   if t["rank_before"] and t["rank_after"] and t["rank_after"] < t["rank_before"])
    worsened = sum(1 for t in per_task
                   if t["rank_before"] and t["rank_after"] and t["rank_after"] > t["rank_before"])
    print(f"  gold 名次变好 {improved} 题，变差 {worsened} 题")

    print("\n=== 判读 ===")
    g, o = median(tie_gold), median(tie_other)
    diff = (g - o) if (g is not None and o is not None) else 0.0
    if diff <= -0.10:
        verdict = "1 有区分力，值得做 tie-break"
    elif diff <= -0.05:
        verdict = "2 弱区分力，可做但别期待"
    else:
        verdict = "3 无区分力，不做"
    print(f"  同票组内 consumer 差 {diff:+.3f} → **{verdict}**")
    print(f"  top-15 变化率 {changed_tasks / max(1, len(per_task)):.1%} "
          f"→ {'tie-break 动得动排序' if changed_tasks / max(1, len(per_task)) >= 0.05 else 'tie-break 基本动不了排序'}")

    out = ROOT / "runs/curaloc-base/040-curaloc-consumer-signal" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": len(per_task),
        "median_consumer_gold_all": median(gold_consumers),
        "median_consumer_other_all": median(other_consumers),
        "median_consumer_gold_tied": g,
        "median_consumer_other_tied": o,
        "tie_diff": diff,
        "reason_define_rate_gold": round(g_rate, 4),
        "reason_define_rate_other": round(o_rate, 4),
        "flip_tasks": changed_tasks,
        "flip_rate": round(changed_tasks / max(1, len(per_task)), 4),
        "mean_changed_files": round(sum(flips) / max(1, len(flips)), 3),
        "gold_gain_distribution": dict(sorted(gains.items())),
        "improved": improved, "worsened": worsened,
        "tie_tasks": tie_tasks, "verdict": verdict,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in per_task), encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
