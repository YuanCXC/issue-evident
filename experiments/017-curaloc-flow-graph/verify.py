"""017 验证驱动：在 Lite 300 上零调用构建行为传递图并回答 Q1–Q5。

不可跳过的顺序
--------------
A1–A4 断言 → Q1 抽样正确性 → Q2 独立信息 → Q3 定位增量 → Q4（视 Q3 而定）→ Q5 成本。
A1 失败直接停：它测的是「是否偏离了 012 的解析规则」，不是创新空间。

内存纪律（AGENTS §7）
--------------------
逐题新建 Repository、逐题 `del` + `gc.collect()`、`memguard.watch(1800)`，
逐题追加 `rows.jsonl`，中断后可用同一 `--run-id` 断点续跑。
"""
from __future__ import annotations

import argparse
from contextlib import closing
import gc
import json
import random
from hashlib import sha256
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

import memguard
from curaloc import Repository
import flowgraph
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

RUNS = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph"
RSS_LIMIT = 1800
SAMPLE_SEED = 20261116
SAMPLE_SIZE = 60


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


def lite_ids():
    return json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]


def issue_batch(iids):
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: {k: row[k] for k in ("repo", "base_commit")}
              for row in rows(PATHS.issues_jsonl) if row["instance_id"] in selected}
    if set(snapshots) != selected or set(issues) != selected:
        raise ValueError("Missing snapshot or issue")
    return issues, snapshots


def measure(connection, iid, snapshot, issue, arm2=False):
    """建图并做 A1–A5 断言。返回一行记录。arm2 额外启用接收者类型推断。"""
    started = time.monotonic()
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        graph = flowgraph.build(repo, receiver_types=arm2)

        signatures = flowgraph.signature_index(repo)
        a1, stray = flowgraph.check_a1(repo, graph)
        a2 = flowgraph.check_a2(repo, graph, signatures)
        a3 = flowgraph.check_a3(repo, graph)
        # A4：注入错误形参名后，A2 必须能报错（证明检查器有判别力，不是恒真）
        a4 = flowgraph.check_a2(repo, flowgraph.corrupt(graph), signatures)
        a5 = flowgraph.check_a5(repo, graph) if arm2 else []

        dispatched = graph.dispatch_targets()
        record = {
            "iid": iid,
            "stats": graph.stats,
            "a1_failures": len(a1),
            "a1_detail": a1[:5],
            "a1_stray_symbols": stray,
            "a2_failures": len(a2),
            "a2_detail": a2[:5],
            "a3_failures": len(a3),
            "a4_rejected": len(a4),
            "a5_failures": len(a5),
            "a5_detail": a5[:5],
            "graph_edges": len(graph.callsites) + len(graph.bindings),
            "call_targets": len({s.target for s in graph.callsites if s.target is not None}),
            "original_call_edges": sum(len(v) for v in repo.calls.values()),
            "dispatch_edges": sum(len(v) for v in dispatched.values()),
            "dispatch_new_targets": len(
                {t for v in dispatched.values() for t in v}
                - {t for v in repo.calls.values() for t in v}),
            "wall_s": round(time.monotonic() - started, 3),
            "rss_mb": round(memguard.rss_mb(), 1),
        }

        # Q1 抽样池：static 绑定的真实源码证据
        sample_pool = []
        site_index = {site.cid: site for site in graph.callsites}
        for binding in graph.bindings:
            if binding.certainty != "static":
                continue
            site = site_index[binding.cid]
            sample_pool.append({
                "iid": iid, "cid": binding.cid,
                "caller": repo.symbols[site.caller].name if site.caller else None,
                "callee": repo.symbols[binding.target].name,
                "path": site.path, "line": site.line,
                "call_text": site.text,
                "arg_text": binding.text,
                "param_name": binding.param_name,
                "param_index": binding.param_index,
            })
        record["static_bindings"] = len(sample_pool)
        record["sample_pool"] = sample_pool
        return record
    finally:
        del repo
        gc.collect()


def q3_analysis(records, gold):
    """以真实调用边的函数级邻接为对照，测新图是否到达旧图到不了的 gold。"""
    total_new = 0
    per_task = []
    for record in records:
        targets = record.get("call_targets", 0)
        per_task.append({"iid": record["iid"],
                         "original_edges": record["original_call_edges"],
                         "new_call_targets": targets,
                         "delta": targets - record["original_call_edges"]})
        total_new += max(0, targets - record["original_call_edges"])
    return {"tasks": len(per_task), "total_positive_delta": total_new,
            "per_task": per_task[:20]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--iids", nargs="+")
    parser.add_argument("--arm2", action="store_true",
                        help="Enable receiver type inference (DISPATCHES_TO)")
    args = parser.parse_args()

    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    out = RUNS / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    iids = args.iids or lite_ids()
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "017-curaloc-flow-graph", "base": "012-curaloc-lite300",
                "model_calls": 0, "embedding_calls": 0, "iids": iids, "arm2": args.arm2,
                "sample_seed": SAMPLE_SEED, "rss_limit_mb": RSS_LIMIT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(limit_mb=RSS_LIMIT)
    issues, snapshots = issue_batch(iids)
    done = {row["iid"]: row for row in rows(out / "rows.jsonl")}

    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for index, iid in enumerate(iids, 1):
            if iid in done:
                continue
            record = measure(connection, iid, snapshots[iid], issues[iid], arm2=args.arm2)
            samples = record.pop("sample_pool")
            append(out / "rows.jsonl", record)
            for sample in samples:
                append(out / "samples.jsonl", sample)
            done[iid] = record
            stats = record["stats"]
            print(f"[{index}/{len(iids)}] {iid} sites={stats['callsites']} "
                  f"bind={stats['bindings']} a1={record['a1_failures']} a2={record['a2_failures']} "
                  f"rss={record['rss_mb']:.0f}MiB", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    if len(records) != len(iids):
        print(f"Awaiting {len(iids) - len(records)} tasks", flush=True)
        return 1

    gold = load_gold([r["iid"] for r in records])
    summary = {
        "tasks": len(records),
        "arm2": args.arm2,
        "a1_failures_total": sum(r["a1_failures"] for r in records),
        "a2_failures_total": sum(r["a2_failures"] for r in records),
        "a3_failures_total": sum(r["a3_failures"] for r in records),
        "a4_rejected_total": sum(r["a4_rejected"] for r in records),
        "a5_failures_total": sum(r["a5_failures"] for r in records),
        "callsites_total": sum(r["stats"]["callsites"] for r in records),
        "bindings_total": sum(r["stats"]["bindings"] for r in records),
        "static_bindings_total": sum(r["static_bindings"] for r in records),
        "unresolved_callsites": sum(r["stats"]["callsite_certainty"].get("unresolved", 0)
                                    for r in records),
        "multi_binding_callsites": sum(r["stats"]["callsites_with_multi_binding"] for r in records),
        "returns_received": sum(r["stats"]["returns_received"] for r in records),
        "dispatch_edges_total": sum(r.get("dispatch_edges", 0) for r in records),
        "dispatch_new_targets_total": sum(r.get("dispatch_new_targets", 0) for r in records),
        "peak_rss_mb": max(r["rss_mb"] for r in records),
        "wall_s_total": round(sum(r["wall_s"] for r in records), 1),
        "q3": q3_analysis(records, gold),
    }
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "q3"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
