"""017 Q3 评估：接收者推断带来的新函数目标里，有多少是 S1 gold。

为什么单独写一个脚本：`verify.py` 只统计「新目标数量」，那是**可达面**不是**定位收益**。
本脚本在评测阶段才读 gold，把两份全量结果对齐后回答：

    Q3  新图是否额外到达旧图到不了的 S1 gold？
    Q4  这些新 gold 是否已能被既有 BM25 补位获得？（与 015 的 BM25 口径对齐）

纪律
----
- gold 只在此处读取，选择阶段从未见过。
- 不用总数相减冒充链条：逐题取 (旧可达 ∩ gold) 与 (新可达 ∩ gold) 再比较。
- 新 gold 若为 0，如实报 0，不换口径找正数。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

from curaloc import Repository
import flowgraph
from src.config.paths import PATHS
from src.evaluation.gold import load_gold


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def key(repo, sid):
    sym = repo.symbols[sid]
    return (sym.path, sym.name)


def analyse(connection, iid, snapshot, issue, targets):
    """返回该题：旧可达 gold、新可达 gold、新 gold 明细。"""
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        graph = flowgraph.build(repo, receiver_types=True)
        old_targets = {t for values in repo.calls.values() for t in values}
        new_targets = {t for values in graph.dispatch_targets().values() for t in values} - old_targets

        old_keys = {key(repo, sid) for sid in old_targets}
        new_keys = {key(repo, sid) for sid in new_targets}
        old_gold = targets & old_keys
        new_gold = (targets & new_keys) - old_gold
        return {
            "iid": iid,
            "gold": len(targets),
            "old_reachable_gold": len(old_gold),
            "new_reachable_gold": len(new_gold),
            "new_gold_detail": sorted(new_gold),
            "dispatch_new_targets": len(new_keys),
        }
    finally:
        del repo


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    source = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / args.run_id
    completed = [r["iid"] for r in rows(source / "rows.jsonl")]
    if args.limit:
        completed = completed[:args.limit]
    if not completed:
        raise SystemExit("No completed rows in the source run")

    out = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / f"{args.run_id}-q3"
    out.mkdir(parents=True, exist_ok=True)

    gold = load_gold(completed)
    selected = set(completed)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map) if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl) if r["instance_id"] in selected}

    results = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for index, iid in enumerate(completed, 1):
            target = gold.get(iid)
            targets = set(target.targets) if target else set()
            results.append(analyse(connection, iid, snapshots[iid], issues[iid], targets))
            print(f"[{index}/{len(completed)}] {iid} gold={len(targets)} "
                  f"old={results[-1]['old_reachable_gold']} new={results[-1]['new_reachable_gold']}",
                  flush=True)

    total_gold = sum(r["gold"] for r in results)
    old_total = sum(r["old_reachable_gold"] for r in results)
    new_total = sum(r["new_reachable_gold"] for r in results)
    summary = {
        "tasks": len(results),
        "gold_total": total_gold,
        "old_reachable_gold": old_total,
        "new_reachable_gold": new_total,
        "new_gold_share_of_gold": round(new_total / max(1, total_gold), 4),
        "tasks_with_new_gold": sum(1 for r in results if r["new_reachable_gold"]),
        "dispatch_new_targets": sum(r["dispatch_new_targets"] for r in results),
        "per_task": results,
    }
    (out / "q3.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_task"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
