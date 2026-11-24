"""034 四路检索 + 重排序：能否在删掉三视角后用重排找回前位质量。

## 用户 2026-11-19 的提议

> 四路检索的覆盖能力更强，三视角就可以删了。
> 之后在四路检索之后进行重排序，提高前几位的能力。

拆成两件事：
  1. **删三视角**：029 已测 —— `A2_rrf10`（四路 top-10）`gold_admitted` 268 > 基线 259，
     但 **@1 从 130 掉到 111**。覆盖变强、前位变弱，两者同时成立。
  2. **加重排序修前位**：本轮要测的事。

## 必须先说清的一个约束

重排序**只能重排它有意见的候选**。若模型从没提名某文件，它对该文件无判断，
重排不能把它提上来。故重排的天花板 = 「四路候选池 ∩ 模型提名」。

029 实测 `A4_fusion` 与 `A2_rrf10` 的文件交集**中位仅 4.0/10** ——
四路 top-10 里有 6 个是模型没提名过的。本轮把这个天花板逐题量出来。

## 七条臂（全部零新增模型调用，复用已有 S1 回复作为重排信号）

| 臂 | 做法 |
|---|---|
| `B0_curaloc` | 三视角原样（基线，不剔测试） |
| `B0_curaloc_nt` | 同上去掉测试文件（诊断，量剔除的净效应） |
| `B1_four10` | 四路 RRF 前 10（剔测试） |
| `B2_pool50_votes_gate` | 四路前 50 为池，模型提名过的按票数前置，其余按四路序补 |
| `B3_pool50_consumer_gate` | 同上，但用 `consumer` 分数排（低分优先，低=定义行为） |
| `B4_pool50_both` | 票数优先，同票按 `consumer` 低分优先 |
| `B5_pool50_union_gate` | 池扩到「四路前 50 ∪ 模型提名」，再按票数前置 |

`B2`–`B5` 的池只做「取 50」，最终都取前 10 过同一个 `admit()`。

## 重排信号为什么要用「门控」而不是「加权」

模型给的是**离散的（提名/未提名）+ 票数 1–3**，四路给的是**连续名次**。
两者量纲不可比（与 029 §3 同源的问题）。故做法是：

  1. 池内被模型提名过的文件，按（票数降序，consumer 升序）前置；
  2. 池内模型没提名的，保持四路原序接在后面。

这样重排只改「模型有意见的那部分」，不污染其余部分 —— 也保证结果是可归因的。

用法：
    py -3.12 experiments/034-curaloc-fouroute-rerank/precheck.py --run-id <批次名> [--limit N]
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
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/029-curaloc-s1-four-route"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from curaloc import PERSPECTIVES, Repository, json_object
from precheck import four_routes, fill, nominations, parse_s1, rrf
from run import RUNS, issue_batch
from pool import _is_test_path, tokenize_text
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
F, T = 10, 3
KS = (1, 3, 5, 10)
POOL = 50
RSS_LIMIT = 2400
FUNCTIONS = ("function", "method")
ARMS = ("B0_curaloc", "B0_curaloc_nt", "B1_four10", "B2_pool50_votes_gate",
        "B3_pool50_consumer_gate", "B4_pool50_both", "B5_pool50_union_gate")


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


def vote_table(reply):
    """{path: (票数, [consumer...])}，视角内去重。"""
    parsed = parse_s1(reply) or {}
    table = {}
    for perspective in PERSPECTIVES:
        seen = set()
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path in seen:
                continue
            seen.add(path)
            consumer = vote.get("consumer")
            if not isinstance(consumer, (int, float)) or isinstance(consumer, bool):
                consumer = None
            if path not in table:
                table[path] = [0, []]
            table[path][0] += 1
            table[path][1].append(consumer)
    return {path: (count, consumers) for path, (count, consumers) in table.items()}


def gate_order(pool, table, mode):
    """池内被模型提名过的前置，其余保持池序。"""
    inside = [path for path in pool if path in table]
    outside = [path for path in pool if path not in table]

    def low(path):
        values = [c for c in table[path][1] if c is not None]
        return min(values) if values else 0.5

    def high(path):
        values = [c for c in table[path][1] if c is not None]
        return -max(values) if values else -0.5

    if mode == "votes":
        inside.sort(key=lambda path: (-table[path][0], path))
    elif mode == "consumer":
        inside.sort(key=lambda path: (low(path), path))
    elif mode == "both":
        inside.sort(key=lambda path: (-table[path][0], low(path), path))
    else:
        raise ValueError(mode)
    return inside + outside


def measure(repo, files, gold_keys, gold_files):
    files = list(files)[:F]
    admitted = repo.admit(files)
    keys = {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in admitted
            if repo.symbols[sid].kind in FUNCTIONS}
    hit = gold_keys & keys
    return {
        "files": files,
        "gold_admitted": len(hit),
        "complete": bool(gold_keys) and hit == gold_keys,
        "admitted_n": len(admitted),
        "file_hit": {str(k): bool(set(files[:k]) & gold_files) for k in KS},
    }


def analyse(repo, iid, issue_text, reply, scoped, gold_files, gold_keys):
    terms = tokenize_text(issue_text)
    routes = four_routes(repo, terms)
    table = vote_table(reply)
    nominated = nominations(reply)

    four = [p for p in routes["fused"] if not _is_test_path(p)]
    clean_scoped = [p for p in scoped if not _is_test_path(p)]
    clean_scoped = fill(clean_scoped, [p for p in scoped if not _is_test_path(p)], F)

    pool = four[:POOL]
    union_pool = pool + [p for p in nominated if p not in pool and not _is_test_path(p)]

    picks = {
        "B0_curaloc": list(scoped[:F]),
        "B0_curaloc_nt": clean_scoped,
        "B1_four10": four[:F],
        "B2_pool50_votes_gate": gate_order(pool, table, "votes"),
        "B3_pool50_consumer_gate": gate_order(pool, table, "consumer"),
        "B4_pool50_both": gate_order(pool, table, "both"),
        "B5_pool50_union_gate": gate_order(union_pool, table, "both"),
    }
    gold = set(gold_files)
    arms = {name: measure(repo, files, gold_keys, gold) for name, files in picks.items()}

    # 天花板：四路前 50 里，被模型提名过、且是 gold 的文件有几个
    pool_gold = {path for path in pool if path in gold}
    pool_gold_nominated = {path for path in pool_gold if path in table}
    # 前 10 里模型没提名过的（重排不可能提上来）
    top10 = four[:F]
    top10_unreachable = [p for p in top10 if p not in table]
    return {
        "iid": iid,
        "gold_files": sorted(gold),
        "gold_keys": sorted([list(k) for k in gold_keys]),
        "nominated": len(nominated),
        "arms": arms,
        "ceiling": {
            "pool_gold": len(pool_gold),
            "pool_gold_nominated": len(pool_gold_nominated),
            "top10_not_nominated": len(top10_unreachable),
        },
        "rss_mb": round(memguard.rss_mb(), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    replies = {row["iid"]: row["text"] for row in rows(SOURCE / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold and iid in replies)
    if args.limit:
        iids = iids[:args.limit]

    out = ROOT / "runs/s1-file-selection/034-curaloc-four-route-rerank" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "034-curaloc-four-route-rerank",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "embedding_calls": 0, "iids": iids, "ks": list(KS),
                "pool": POOL, "arms": list(ARMS), "f_t": [F, T]}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl") if "arms" in row}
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
                record = analyse(repo, iid, issues[iid]["problem_statement"], replies[iid],
                                 baseline[iid].get("scoped_files") or [],
                                 set(gold[iid].gold_files), gold[iid].key_set())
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
               "gold_functions": total_keys, "ks": list(KS), "arms": {}}
    for name in ARMS:
        summary["arms"][name] = {
            "file_hit": {str(k): sum(r["arms"][name]["file_hit"][str(k)] for r in records)
                         for k in KS},
            "gold_admitted": sum(r["arms"][name]["gold_admitted"] for r in records),
            "complete": sum(r["arms"][name]["complete"] for r in records),
            "admitted_n": sum(r["arms"][name]["admitted_n"] for r in records),
        }
    summary["ceiling"] = {
        key: sum(r["ceiling"][key] for r in records)
        for key in ("pool_gold", "pool_gold_nominated", "top10_not_nominated")}
    summary["peak_rss_mb"] = max((r["rss_mb"] for r in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total_files} 个 gold 文件 / {total_keys} 个 gold 函数 ===")
    head = "  {:<24s}{:>6s}{:>6s}{:>6s}{:>7s}{:>10s}{:>9s}{:>9s}".format(
        "arm", "@1", "@3", "@5", "@10", "admitted", "complete", "cand")
    print(head)
    for name in ARMS:
        c = summary["arms"][name]
        print("  {:<24s}{:>6d}{:>6d}{:>6d}{:>7d}{:>10d}{:>9d}{:>9d}".format(
            name, c["file_hit"]["1"], c["file_hit"]["3"], c["file_hit"]["5"],
            c["file_hit"]["10"], c["gold_admitted"], c["complete"], c["admitted_n"]))
    print()
    ceil = summary["ceiling"]
    print(f"  重排天花板：四路前 {POOL} 里的 gold 文件 {ceil['pool_gold']} 个，"
          f"其中模型提名过的 {ceil['pool_gold_nominated']} 个")
    print(f"  四路 top-10 里模型没提名过的文件：合计 {ceil['top10_not_nominated']} 个"
          f"（{ceil['top10_not_nominated'] / (len(records) * F):.1%} 的名额，重排无法触及）")
    print()
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
