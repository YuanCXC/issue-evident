"""041 模型自己给的顺序到底值不值钱：票数计数 vs 模型排序。

## 040 挖出来的事实

CuraLoc 的 `ranked_files()` 只保留了两样东西：

    paths = sorted(evidence, key=lambda path: -len(evidence[path]))[:15]

1. **哪个文件被提名**（集合成员）
2. **被几个视角提名**（票数）

模型的**视角内顺序**被完整丢弃。而 040 测出：

| 同票组内 | 最小位置中位数 |
|---|---:|
| gold 文件 | **1.0** |
| 其余文件 | **5.0** |

即模型把正确的文件放在了自己列表的第 1 位，而 CuraLoc 用「票数」把它和
另外两个被提名的文件并列，再靠 dict 插入序随便排。

## 本轮的问题

**把「票数优先」换成「模型顺序优先」，文件层会变好还是变差？**

这条改动的意义：它不动任何模型调用、不动 `admit()`、不动检索器，
只改 `sorted()` 的 key。属于「白拿的改进」这一类，但也可能白拿不到。

## 七条排序规则（全部零模型、零 `admit()`）

| 规则 | 排序依据 |
|---|---|
| `votes_stable` | 现状：票数降序，同票按插入序（= ownership 优先） |
| `rrf3` | 三视角 RRF 名次（完全丢弃票数） |
| `votes_then_rrf` | 票数降序，同票用 RRF |
| `quota_6_2_2` | ownership 6 + execution 2 + enforcement 2 |
| `position_min` | 三视角里的最小位置（越靠前越优先） |
| `perspective_first` | ownership 序整条 → execution 新增 → enforcement 新增 |
| `rrf2_oe` | 只用 ownership + execution 的 RRF |

## 一个必须写明的口径限制

真实 `ranked_files()` 在两处会**扩张**：

1. `[:15]` 截断（先从全票数序里取前 15）
2. `file_neighbors` 补到 10（`F`），扩展上限 8、每种子至多 2

第 2 步需要 `Repository`。本脚本**不加载 Repository**，故只衡量
「扩张之前」的名次。这对判读的代价：**只能比较排序规则谁更好，
不能直接与 029 的 A0 读数（130）对齐**。

为补偿，本脚本额外报 `scoped_stable`：直接读基线落盘的 `scoped_files`
（已含扩张），作为扩张后口径的参照点，确认稳定序在这一层能复现。

## 判据（读数之前冻结）

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 某规则 @1 比 `votes_stable` 高 ≥ 10 题 | **模型的顺序确实被浪费了**，值得改 `sorted()` 的 key |
| 2 | 某规则 @1 高 5–10 题 | 弱改进，可做但需 `admit()` 层复核 |
| 3 | 全部规则 @1 不高于 `votes_stable` + 5 | 票数计数是对的，模型顺序不可信，不改 |
| 4 | 某规则 @3/@10 明显更高而 @1 更低 | 存在位置权衡，需按目标 K 选择 |

用法：
    py -3.12 experiments/041-curaloc-model-order/probe.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

from curaloc import PERSPECTIVES

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
D034 = ROOT / "runs/s1-file-selection/034-curaloc-four-route-rerank/20261118-rerank300"
KS = (1, 3, 5, 10, 15)
RRF_K = 60
RULES = ("votes_stable", "rrf3", "votes_then_rrf", "quota_6_2_2",
         "position_min", "perspective_first", "rrf2_oe")
QUOTA = {"ownership": 6, "execution": 2, "enforcement": 2}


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
    """每个视角各自的有序去重列表。"""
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
    """按规则给出文件序（未截断、未扩张）。"""
    all_lists = [lists[p] for p in PERSPECTIVES]
    votes = defaultdict(int)
    first = {}
    position = defaultdict(list)
    for name, order in zip(PERSPECTIVES, all_lists):
        for rank, path in enumerate(order, 1):
            votes[path] += 1
            first.setdefault(path, len(first))
            position[path].append(rank)

    if rule == "votes_stable":
        return sorted(votes, key=lambda p: (-votes[p], first[p]))
    if rule == "rrf3":
        score = rrf_score(all_lists)
        return sorted(votes, key=lambda p: (-score[p], first[p]))
    if rule == "votes_then_rrf":
        score = rrf_score(all_lists)
        return sorted(votes, key=lambda p: (-votes[p], -score[p], first[p]))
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
    if rule == "rrf2_oe":
        score = rrf_score([lists["ownership"], lists["execution"]])
        return sorted(votes, key=lambda p: (-score.get(p, 0.0), first[p]))
    raise ValueError(rule)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    d034 = {r["iid"]: r for r in rows(D034 / "rows.jsonl")}
    replies = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
               if r.get("stage") == "files" and r.get("status") == "ok"}
    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    iids = sorted(set(d034) & set(replies))
    print(f"tasks {len(iids)}")

    hits = {rule: {k: 0 for k in KS} for rule in RULES}
    scoped_hits = {k: 0 for k in KS}
    changes = defaultdict(int)
    empty = 0

    for iid in iids:
        lists = lists_of(parse_s1(replies[iid]))
        gold = set(d034[iid]["gold_files"])
        stable = order_of(lists, "votes_stable")
        if not stable:
            empty += 1
            continue
        for rule in RULES:
            order = order_of(lists, rule)
            for k in KS:
                if set(order[:k]) & gold:
                    hits[rule][k] += 1
        scoped = list(baseline[iid].get("scoped_files") or [])[:15]
        for k in KS:
            if set(scoped[:k]) & gold:
                scoped_hits[k] += 1
        for rule in RULES:
            if rule != "votes_stable" and order_of(lists, rule)[:15] != stable[:15]:
                changes[rule] += 1

    total = len(iids) - empty
    print(f"有效题 {total}（无提名 {empty}）\n")
    print("=== 扩张前的名次（只比排序规则，不与 029 的 A0 直接对齐）===")
    print(f"  {'rule':<20s}{'@1':>6s}{'@3':>6s}{'@5':>6s}{'@10':>7s}{'@15':>7s}{'top15变化':>11s}")
    for rule in RULES:
        h = hits[rule]
        print(f"  {rule:<20s}{h[1]:>6d}{h[3]:>6d}{h[5]:>6d}{h[10]:>7d}{h[15]:>7d}"
              f"{changes.get(rule, 0):>11d}")
    print(f"  {'scoped_stable(含扩张)':<20s}{scoped_hits[1]:>6d}{scoped_hits[3]:>6d}"
          f"{scoped_hits[5]:>6d}{scoped_hits[10]:>7d}{scoped_hits[15]:>7d}{'—':>11s}")

    print("\n=== 各规则相对 votes_stable 的差 ===")
    base = hits["votes_stable"]
    for rule in RULES:
        if rule == "votes_stable":
            continue
        d = {k: hits[rule][k] - base[k] for k in KS}
        print(f"  {rule:<20s} @1 {d[1]:+4d}  @3 {d[3]:+4d}  @5 {d[5]:+4d}  "
              f"@10 {d[10]:+4d}  @15 {d[15]:+4d}")

    print("\n=== 判读 ===")
    best = max((r for r in RULES if r != "votes_stable"),
               key=lambda r: hits[r][1])
    gain = hits[best][1] - base[1]
    print(f"  最佳替代 {best}：@1 {hits[best][1]} vs 现状 {base[1]}（{gain:+d}）")
    if gain >= 10:
        verdict = "1 模型的顺序确实被浪费了，应改 sorted() 的 key"
    elif gain >= 5:
        verdict = "2 弱改进，需 admit() 层复核"
    elif gain <= 4:
        verdict = "3 票数计数是对的，模型顺序不可信，不改"
    else:
        verdict = "4 存在位置权衡"
    print(f"  按判据序：**{verdict}**")

    out = ROOT / "runs/s1-file-selection/041-curaloc-model-order" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": total, "ks": list(KS), "hits": hits,
        "scoped_stable": scoped_hits, "changes": dict(changes),
        "best": best, "gain_at_1": gain, "verdict": verdict,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}/summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
