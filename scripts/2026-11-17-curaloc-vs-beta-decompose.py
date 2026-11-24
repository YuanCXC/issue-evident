"""CuraLoc 与 beta 的差距分解：同题、同 gold、零模型调用。

回答一个问题：CuraLoc 展示 133 个 gold，beta 检查 177 个，差在哪一层？

三层读数，逐题落盘：
  admitted      CuraLoc 的准入池（`Repository.admit()`）
  ordered       CuraLoc 的取证序（`evidence_order()`，即 final_prompt 的实际输入）
  shown         无上限上下文时 final_prompt 真正装进去的块
  beta_pool    beta 的 `candidate_retrieved` 去重
  beta_insp    beta 的 `candidate_inspected` 去重
  beta_top10   beta 的 `rankings.functions[:10]`

用法：
    py -3.12 scripts/2026-11-17-curaloc-vs-beta-decompose.py --run-id <批次名> [--limit N]

续跑：已落盘的 iid 跳过。内存：每题新建 `Repository`，用完即释放。
预计：约 9.5 s/题（300 题 ≈ 48 min），峰值 RSS < 1.5 GiB。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/012-curaloc/code"))
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

from curaloc import Repository, evidence_order, final_prompt, json_object
from run import PATHS, RUNS, issue_batch, load_gold, rows as readrows

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
BETA_ROOT = Path(os.environ.get("BETA_ROOT", r"E:\Code_Personal\Subject\evident-beta"))
BETA_ARM = BETA_ROOT / "exp/results/benchmark/iteration42-lite-span"
FUNCTIONS = {"function", "method"}
CUTS = (4, 8, 12, 16, 24, 32, 64)


def beta_tables():
    """按 instance_id 建 beta 的 trace 与结果索引。"""
    trace, result = {}, {}
    for shard in sorted(os.listdir(BETA_ARM)):
        traces = BETA_ARM / shard / "traces"
        if traces.is_dir():
            for name in os.listdir(traces):
                path = traces / name
                with path.open(encoding="utf-8") as stream:
                    trace[json.loads(stream.readline())["instance_id"]] = path
        table = BETA_ARM / shard / "results.jsonl"
        if table.exists():
            with table.open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    result[row["instance_id"]] = row
    return trace, result


def beta_layer(trace_path):
    """返回 beta 的候选池与已检查集合，按首次出现顺序。"""
    by_id, pool, checked = {}, [], set()
    with trace_path.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            kind, payload = event["event_type"], event["payload"]
            if kind == "candidate_retrieved":
                key = (payload.get("path"), payload.get("symbol"))
                by_id[payload.get("candidate_id")] = (key, payload.get("kind"))
                if payload.get("symbol") and payload.get("kind") == "ENTITY" and key not in pool:
                    pool.append(key)
            elif kind == "candidate_inspected":
                checked.add(payload.get("candidate_id"))
    inspected = []
    for cid in checked:
        seen = by_id.get(cid)
        if seen and seen[0][1] and seen[1] == "ENTITY" and seen[0] not in inspected:
            inspected.append(seen[0])
    return pool, inspected


def keys(repo, sids):
    return [[repo.symbols[sid].path, repo.symbols[sid].name] for sid in sids
            if repo.symbols[sid].kind in FUNCTIONS]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    table = out / "rows.jsonl"

    base = {row["iid"]: row for row in readrows(SOURCE / "rows.jsonl") if row["outcome"] == "ok"}
    plans = {row["iid"]: row for row in readrows(SOURCE / "requests.jsonl")
             if row.get("stage") == "plan" and row.get("status") == "ok" and row["iid"] in base}
    gold = load_gold(base)
    ids = [iid for iid in base if iid in plans]
    trace, result = beta_tables()
    ids = [iid for iid in ids if iid in trace]
    if args.limit:
        ids = ids[:args.limit]

    done = {json.loads(line)["iid"] for line in table.open(encoding="utf-8")} if table.exists() else set()
    pending = [iid for iid in ids if iid not in done]
    print(f"tasks {len(ids)} | pending {len(pending)} | gold "
          f"{sum(len(gold[i].key_set()) for i in ids)}", flush=True)

    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection, \
            table.open("a", encoding="utf-8") as sink:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                admitted = repo.admit(base[iid]["scoped_files"])
                route = json_object(plans[iid]["text"])
                ordered, starts, assessments = evidence_order(repo, route, admitted)
                _, shown = final_prompt(issues[iid]["problem_statement"], repo, route, ordered,
                                        starts, assessments, lambda text: True)
                row = {
                    "iid": iid,
                    "gold": sorted([list(key) for key in gold[iid].key_set()]),
                    "admitted_n": len(admitted),
                    "ordered_n": len(ordered),
                    "shown_n": len(shown),
                    "admitted_keys": keys(repo, admitted),
                    "ordered_keys": keys(repo, ordered),
                }
            finally:
                del repo
                import gc
                gc.collect()
            pool, inspected = beta_layer(trace[iid])
            row["beta_pool_keys"] = pool
            row["beta_insp_keys"] = inspected
            row["beta_top"] = [[x["path"], x["symbol"]]
                               for x in result[iid]["rankings"]["functions"][:10]]
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            if number % 25 == 0 or number == len(pending):
                elapsed = time.time() - started
                print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                      f"eta {elapsed / number * (len(pending) - number):.0f}s", flush=True)

    rows = [json.loads(line) for line in table.open(encoding="utf-8")]
    total = sum(len(set(map(tuple, row["gold"]))) for row in rows)

    def tally(pick):
        return sum(len(set(map(tuple, row["gold"])) & {(a, b) for a, b in pick(row)})
                   for row in rows)

    layers = {
        "curaloc_ordered_all": lambda r: r["ordered_keys"],
        "curaloc_admitted": lambda r: r["admitted_keys"],
        "beta_pool": lambda r: r["beta_pool_keys"],
        "beta_inspected": lambda r: r["beta_insp_keys"],
        "beta_top10": lambda r: r["beta_top"],
    }
    summary = {"tasks": len(rows), "gold": total,
               "full": {name: tally(fn) for name, fn in layers.items()},
               "curve": {str(cut): {name: tally(lambda r, fn=fn, cut=cut: fn(r)[:cut])
                                    for name, fn in layers.items()} for cut in CUTS},
               "bound": {"ordered_blocks": sum(r["ordered_n"] for r in rows),
                         "shown_unbounded": sum(r["shown_n"] for r in rows)}}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                      encoding="utf-8")

    print()
    print("=== 全量 ===")
    for name, value in summary["full"].items():
        print(f"  {name:22s} {value:3d} / {total} = {value / total:.3f}")
    print()
    print("=== 截断曲线 ===")
    for cut in CUTS:
        cells = "  ".join(f"{name.split('_')[-1]}={summary['curve'][str(cut)][name]:3d}"
                          for name in layers)
        print(f"  K={cut:<3d} {cells}")
    print()
    print(f"上下文是否绑死：ordered {summary['bound']['ordered_blocks']} 块，"
          f"无上限展示 {summary['bound']['shown_unbounded']} 块 → "
          f"{'不绑死' if summary['bound']['ordered_blocks'] == summary['bound']['shown_unbounded'] else '有截断'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
