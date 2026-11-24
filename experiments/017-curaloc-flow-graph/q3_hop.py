"""017 Q3 正解：固定 CuraLoc 自己的 S2 起点与跳数预算，比较旧图与新图到达的 gold。

为什么不用全局可达性
--------------------
全局口径下新增目标 1,539 个、占函数宇宙 1.18%，而 gold 密度仅 5.4e-05，
随机期望命中 0.083 —— **该口径在构造上功效不足**，观测到 0 无法区分
「精准找回」与「随机扩张」。这与本项目既有纪律一致：口径错了，读数没有解释力。

正确的口径是用户 Q3 的原文：**固定相同起点和检查预算**。
故本脚本：
  1. 从 012 落盘的 S2 计划回复里取模型真实选出的起点（不是 gold，不是 oracle）；
  2. 在旧图（`repo.calls`）与旧图＋推断图（＋`dispatched`）上各做 ≤H 跳 BFS；
  3. 比较两种扩张到达的 S1 gold。

H=1 是 CuraLoc 第 5 步的实际行为（「一跳调用者/被调用者/同类方法/重写方法」），
H=2 作为放宽对照单独报，不与 H=1 混算。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

from curaloc import Repository, json_object
import flowgraph
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")
SOURCE = "20261116T003720-siliconflow-lite300"


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def key_of(repo, sid):
    sym = repo.symbols[sid]
    return (sym.path, sym.name)


def plan_starts(repo, plan_reply, admitted):
    """取模型真实选出的起始符号。`admitted` 用于复刻既有校验，避免取到越界 sid。"""
    allowed = set(admitted)
    route = json_object(plan_reply)
    starts = [row["sid"] for row in (route.get("starts") or [])
              if isinstance(row, dict) and type(row.get("sid")) is int and row["sid"] in allowed]
    return list(dict.fromkeys(starts))


def expand(graph, starts, hops):
    """从 starts 出发做 ≤hops 跳 BFS，返回到达集（含起点）。"""
    seen = set(starts)
    frontier = deque((sid, 0) for sid in starts)
    while frontier:
        sid, depth = frontier.popleft()
        if depth >= hops:
            continue
        for near in graph.get(sid, ()):
            if near not in seen:
                seen.add(near)
                frontier.append((near, depth + 1))
    return seen


def admitted_ids(repo, row):
    """复刻 012 的准入集，供起点校验用。

    012 落盘的 `admitted_functions` 是 [(path, name)]，这里转回 sid。
    只用于「起点必须在准入集内」这一条校验，不参与扩张。
    """
    index = {}
    for sid, sym in repo.symbols.items():
        if sym.kind in FUNC_KINDS:
            index.setdefault((sym.path, sym.name), sid)
    return [index[key] for key in map(tuple, row.get("admitted_functions") or []) if key in index]


def analyse(connection, iid, snapshot, issue, targets, row, plan_text):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        graph = flowgraph.build(repo, receiver_types=True)
        admitted = admitted_ids(repo, row)
        starts = plan_starts(repo, plan_text, admitted) if plan_text else []
        if not starts:
            return {"iid": iid, "skipped": "no plan starts"}

        old = {sid: set(v) for sid, v in repo.calls.items()}
        new = defaultdict(set, {sid: set(v) for sid, v in repo.calls.items()})
        for sid, values in graph.dispatch_targets().items():
            new[sid] |= values

        universe = {key_of(repo, sid) for sid, sym in repo.symbols.items() if sym.kind in FUNC_KINDS}
        gold = targets & universe

        result = {"iid": iid, "starts": len(starts), "gold": len(gold)}
        for hops in (1, 2):
            old_reach = {key_of(repo, s) for s in expand(old, starts, hops) if s in repo.symbols}
            new_reach = {key_of(repo, s) for s in expand(new, starts, hops) if s in repo.symbols}
            result[f"h{hops}_old_gold"] = len(gold & old_reach)
            result[f"h{hops}_new_gold"] = len(gold & new_reach)
            result[f"h{hops}_new_extra_gold"] = len((gold & new_reach) - old_reach)
            result[f"h{hops}_new_extra_targets"] = len(new_reach - old_reach)
        return result
    finally:
        del repo


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=24)
    args = parser.parse_args()

    source = ROOT / "baselines/curaloc/runs" / SOURCE
    completed = [r["iid"] for r in rows(source / "rows.jsonl") if r.get("outcome") == "ok"]
    iids = completed[:args.limit]

    # 取 S2 计划回复
    plans = {}
    for event in rows(source / "requests.jsonl"):
        if event.get("stage") == "plan" and event.get("status") == "ok":
            plans[event["iid"]] = event["text"]
    baseline = {r["iid"]: r for r in rows(source / "rows.jsonl") if r.get("outcome") == "ok"}
    iids = [iid for iid in completed if iid in plans and iid in baseline][:args.limit]
    if not iids:
        raise SystemExit("No tasks with a saved plan reply")

    out = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    gold = load_gold(iids)
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map) if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl) if r["instance_id"] in selected}

    results = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for index, iid in enumerate(iids, 1):
            target = gold.get(iid)
            targets = set(target.targets) if target else set()
            row = analyse(connection, iid, snapshots[iid], issues[iid], targets,
                          baseline[iid], plans[iid])
            results.append(row)
            print(f"[{index}/{len(iids)}] {iid} starts={row.get('starts')} gold={row.get('gold')} "
                  f"h1={row.get('h1_old_gold')}->{row.get('h1_new_gold')} "
                  f"extra={row.get('h1_new_extra_gold')}", flush=True)

    usable = [r for r in results if "h1_old_gold" in r]
    summary = {
        "tasks": len(usable),
        "gold_total": sum(r["gold"] for r in usable),
        "h1_old_gold": sum(r["h1_old_gold"] for r in usable),
        "h1_new_gold": sum(r["h1_new_gold"] for r in usable),
        "h1_extra_gold": sum(r["h1_new_extra_gold"] for r in usable),
        "h1_extra_targets": sum(r["h1_new_extra_targets"] for r in usable),
        "h2_old_gold": sum(r["h2_old_gold"] for r in usable),
        "h2_new_gold": sum(r["h2_new_gold"] for r in usable),
        "h2_extra_gold": sum(r["h2_new_extra_gold"] for r in usable),
        "h2_extra_targets": sum(r["h2_new_extra_targets"] for r in usable),
        "tasks_with_h1_extra": sum(1 for r in usable if r["h1_new_extra_gold"]),
        "per_task": results,
    }
    (out / "q3_hop.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_task"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
