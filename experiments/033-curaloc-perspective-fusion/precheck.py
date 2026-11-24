"""033 三视角到底有没有都起作用，以及有没有更合适的融合方式。

## 先修一个会让结论跑偏的实现细节

028 的 `nominated` 臂用的是「按视角顺序拼接、去重」：

    union = ownership 的全部 + execution 新增 + enforcement 新增

`ownership` 排第一，且模型每视角通常给满 10 条，所以**取前 10 就等价于
只看 ownership 的前 10**。这解释了 028 里 `nominated` @1 = 134 = `only_ownership` @1。

而真实 CuraLoc 的 `ranked_files()` 是**按票数降序**：

    paths = sorted(evidence, key=lambda path: -len(evidence[path]))[:15]

两者不是同一个排序。故「三视角有没有都起作用」必须在**真实的股票排序**下重新回答。

## 本轮的六类融合规则

| 记号 | 规则 |
|---|---|
| `votes_stable` | 现状：票数降序，同票按插入序（= ownership 优先） |
| `votes_rrf` | 票数降序，同票用三视角 RRF 名次排 |
| `votes_consumer_lo` | 票数降序，同票按 consumer 低者优先（低 = 定义行为） |
| `votes_consumer_hi` | 票数降序，同票按 consumer 高者优先（反向对照） |
| `rrf3` | 完全按三视角 RRF 名次（不看票数） |
| `quota_6_2_2` | 配额：ownership 6 + execution 2 + enforcement 2，去重补齐 |

全部经同一个 `file_neighbors` 扩展补到 10，再过同一个 `admit()`。

## 另外单列的三个量

1. **每个视角独占文件的贡献**：最终 top-10 里，只被某一个视角提名的文件有几个、
   其中命中 gold 几个 → 回答「谁在真正供血」。
2. **`execution`/`enforcement` 的独有提名** 在 `admit()` 后带来多少 gold。
3. **删掉某视角会损失多少**（单视角 ablation，但这次是真实的股票排序）。

用法：
    py -3.12 experiments/033-curaloc-perspective-fusion/precheck.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import PERSPECTIVES, Repository, evidence_order, json_object
from run import RUNS, issue_batch
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
F, T, L = 10, 3, 60
KS = (1, 3, 5, 10)
RRF_K = 60
RSS_LIMIT = 2400
FUNCTIONS = ("function", "method")
RULES = ("votes_stable", "votes_rrf", "votes_consumer_lo", "votes_consumer_hi",
         "rrf3", "quota_6_2_2")
ABLATIONS = ("drop_ownership", "drop_execution", "drop_enforcement")
QUOTA = {"ownership": 6, "execution": 2, "enforcement": 2}


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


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


def votes_of(parsed, perspectives):
    """返回 {path: [consumer,...]}，以及每个视角各自的有序列表。

    **同一视角内重复提名的 path 只计一票。** 真实的 `ranked_files()` 是：

        if path in repo.source and path not in seen:
            seen.add(path); evidence.setdefault(path, []).append(...)

    即去重发生在**追加证据之前**，故票数 = 「提名过它的视角数」。
    初版把重复项也 append 进 consumer 列表，导致 `len(votes[path])` 变成
    「出现次数」而不是「视角数」，133 道题的票数被抬高（视角内重复路径 373 个）。
    """
    votes = defaultdict(list)
    lists = {}
    for perspective in perspectives:
        seen, order = set(), []
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path in seen:
                continue
            seen.add(path)
            order.append(path)
            consumer = vote.get("consumer")
            if not isinstance(consumer, (int, float)) or isinstance(consumer, bool):
                consumer = None
            votes[path].append(consumer)
        lists[perspective] = order
    return votes, lists


def rrf_rank(lists):
    """三视角等权 RRF 名次。返回 {path: 分数}，分数高者优先。"""
    score = defaultdict(float)
    for order in lists.values():
        for position, path in enumerate(order, 1):
            score[path] += 1.0 / (RRF_K + position)
    return score


def order_paths(votes, lists, rule):
    """按给定规则产出文件序（已去重，未做邻域扩展）。"""
    if rule == "rrf3":
        score = rrf_rank(lists)
        return sorted(score, key=lambda path: (-score[path], path))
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
        # 配额没吃满（视角给得不够）时，按票数补齐
        rest = sorted((p for p in votes if p not in seen),
                      key=lambda path: (-len(votes[path]), path))
        return out + rest
    score = rrf_rank(lists)
    if rule == "votes_stable":
        # dict 插入顺序 = 先遍历的视角先插入，即 ownership 优先
        return sorted(votes, key=lambda path: (-len(votes[path]),
                                               list(votes).index(path)))
    if rule == "votes_rrf":
        return sorted(votes, key=lambda path: (-len(votes[path]), -score[path], path))
    if rule == "votes_consumer_lo":
        def key(path):
            values = [c for c in votes[path] if c is not None]
            low = min(values) if values else 0.5
            return (-len(votes[path]), low, path)
        return sorted(votes, key=key)
    if rule == "votes_consumer_hi":
        def key(path):
            values = [c for c in votes[path] if c is not None]
            high = -max(values) if values else -0.5
            return (-len(votes[path]), high, path)
        return sorted(votes, key=key)
    raise ValueError(rule)


def expand(repo, order, count=F):
    """复刻 `ranked_files()` 的邻域扩展。

    **不截断到 count。** 真实实现是：

        paths = sorted(evidence, ...)[:15]
        for seed in list(paths):
            for path in repo.file_neighbors(seed):
                if len(paths) >= F or expanded >= 8 or added >= 2: break

    注意 `len(paths) >= F` 判断的是**已累积的整个列表**，而 `paths` 从 15 条起步，
    故循环**一开始就 break**——除非前 15 条的票数序本身少于 10 条。

    初版写成 `return paths[:count]`，把 `scoped_files` 从 11–15 条截成 10 条，
    导致 A4 复现失败。**这不是无关的细节**：`admit()` 只用 `paths[:F]`，
    但 `scoped_files` 是落盘原文，必须逐位一致才算复现。
    """
    paths = [path for path in order if path in repo.source][:15]
    if not paths:
        return []
    expanded = 0
    for seed in list(paths):
        added = 0
        for path in repo.file_neighbors(seed):
            if len(paths) >= count or expanded >= 8 or added >= 2:
                break
            if path not in paths:
                paths.append(path)
                added += 1
                expanded += 1
    return paths


def measure(repo, files, gold_keys, gold_files):
    admitted = repo.admit(files)
    keys = {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in admitted
            if repo.symbols[sid].kind in FUNCTIONS}
    hit = gold_keys & keys
    return {
        "files": list(files),
        "gold_admitted": len(hit),
        "complete": bool(gold_keys) and hit == gold_keys,
        "admitted_n": len(admitted),
        "file_hit": {str(k): bool(set(files[:k]) & gold_files) for k in KS},
    }


def analyse(repo, iid, reply, gold_keys, gold_files, scoped):
    parsed = parse_s1(reply)
    votes, lists = votes_of(parsed, PERSPECTIVES)
    record = {"iid": iid, "gold_files": sorted(gold_files),
              "gold_keys": sorted([list(k) for k in gold_keys]),
              "nominated": len(votes), "rules": {}, "ablations": {},
              "support": {str(n): sum(1 for p in votes if len(votes[p]) == n)
                          for n in (1, 2, 3)},
              "list_sizes": {p: len(lists[p]) for p in PERSPECTIVES}}
    if not votes:
        return record

    for rule in RULES:
        files = expand(repo, order_paths(votes, lists, rule))
        record["rules"][rule] = measure(repo, files, gold_keys, gold_files)
    for drop in ABLATIONS:
        kept = tuple(p for p in PERSPECTIVES if p != drop.split("_", 1)[1])
        if not kept:
            continue
        v2, l2 = votes_of(parsed, kept)
        if not v2:
            continue
        files = expand(repo, order_paths(v2, l2, "votes_stable"))
        record["ablations"][drop] = measure(repo, files, gold_keys, gold_files)

    # A4：`votes_stable` 必须逐位复现 012 落盘的 `scoped_files`
    record["reproduces_scoped"] = record["rules"]["votes_stable"]["files"] == list(scoped)

    # 每个视角独占供血：最终 top-10 里只被单个视角提名的文件
    base = record["rules"]["votes_stable"]["files"]
    solo = Counter()
    for path in base:
        supporters = [p for p in PERSPECTIVES if path in lists[p]]
        if len(supporters) == 1:
            solo[supporters[0]] += 1
    record["solo_in_top10"] = dict(solo)
    record["rss_mb"] = round(memguard.rss_mb(), 1)
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/s1-file-selection/033-curaloc-perspective-fusion" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    replies = {row["iid"]: row["text"] for row in rows(SOURCE / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold and iid in replies)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "033-curaloc-perspective-fusion",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "ks": list(KS),
                "rules": list(RULES), "ablations": list(ABLATIONS), "quota": QUOTA,
                "f_t": [F, T]}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl") if "rules" in row}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold files {sum(len(gold[i].gold_files) for i in iids)} | "
          f"gold functions {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    memguard.watch(RSS_LIMIT)
    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                record = analyse(repo, iid, replies[iid], gold[iid].key_set(),
                                 set(gold[iid].gold_files),
                                 baseline[iid].get("scoped_files") or [])
            finally:
                del repo
                gc.collect()
            append(out / "rows.jsonl", record)
            done[iid] = record
            if number % 20 == 0 or number == len(pending):
                elapsed = time.time() - started
                print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                      f"eta {elapsed / number * (len(pending) - number):.0f}s "
                      f"rss {record['rss_mb']:.0f}MB", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    total_files = sum(len(r["gold_files"]) for r in records)
    total_keys = sum(len(r["gold_keys"]) for r in records)
    summary = {"tasks": len(records), "gold_files": total_files,
               "gold_functions": total_keys, "ks": list(KS), "rules": {},
               "ablations": {}, "solo_in_top10": {}}
    for rule in RULES:
        summary["rules"][rule] = {
            "file_hit": {str(k): sum(r["rules"][rule]["file_hit"][str(k)] for r in records)
                         for k in KS},
            "gold_admitted": sum(r["rules"][rule]["gold_admitted"] for r in records),
            "complete": sum(r["rules"][rule]["complete"] for r in records),
            "admitted_n": sum(r["rules"][rule]["admitted_n"] for r in records),
        }
    for drop in ABLATIONS:
        rows_with = [r for r in records if drop in r["ablations"]]
        if not rows_with:
            continue
        summary["ablations"][drop] = {
            "tasks": len(rows_with),
            "gold_admitted": sum(r["ablations"][drop]["gold_admitted"] for r in rows_with),
            "complete": sum(r["ablations"][drop]["complete"] for r in rows_with),
            "file_hit_10": sum(r["ablations"][drop]["file_hit"]["10"] for r in rows_with)}
    solo = Counter()
    for r in records:
        solo.update(r.get("solo_in_top10") or {})
    summary["solo_in_top10"] = dict(solo)
    summary["support"] = {str(n): sum(r["support"][str(n)] for r in records)
                          for n in (1, 2, 3)}
    summary["nomination_redundancy"] = round(
        sum(sum(r["list_sizes"].values()) for r in records)
        / max(1, sum(r["nominated"] for r in records)), 3)
    summary["reproduces_scoped"] = sum(1 for r in records if r.get("reproduces_scoped"))
    summary["peak_rss_mb"] = max((r["rss_mb"] for r in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total_files} 个 gold 文件 / {total_keys} 个 gold 函数 ===")
    print(f"  A4 votes_stable 复现 012 scoped_files："
          f"{summary['reproduces_scoped']}/{len(records)}")
    print(f"  提名冗余倍数：{summary['nomination_redundancy']:.2f}x")
    print(f"  投票支持度分布：{summary['support']}")
    print(f"  top-10 里只被单视角提名的文件：{summary['solo_in_top10']}")
    print()
    head = "  {:<20s}{:>6s}{:>6s}{:>6s}{:>7s}{:>10s}{:>9s}".format(
        "rule", "@1", "@3", "@5", "@10", "admitted", "complete")
    print(head)
    for rule in RULES:
        c = summary["rules"][rule]
        print("  {:<20s}{:>6d}{:>6d}{:>6d}{:>7d}{:>10d}{:>9d}".format(
            rule, c["file_hit"]["1"], c["file_hit"]["3"], c["file_hit"]["5"],
            c["file_hit"]["10"], c["gold_admitted"], c["complete"]))
    print()
    print("  --- 单视角 ablation（真实股票排序）---")
    for drop in ABLATIONS:
        if drop not in summary["ablations"]:
            continue
        c = summary["ablations"][drop]
        print(f"  {drop:<20s} tasks={c['tasks']:3d} gold_admitted={c['gold_admitted']:4d} "
              f"complete={c['complete']:3d} @10={c['file_hit_10']:3d}")
    print()
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
