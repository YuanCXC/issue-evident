"""017 诊断：未解析调用点究竟卡在哪一步，以及哪种关系才有加法空间。

动机
----
第一版实测 astropy-12907 一题 86,463 个调用点里 79,672 个 unresolved（92.1%）。
若这些全部是「外部库调用」，则参数绑定只能覆盖剩下的 7.6%，方向无戏；
若其中有相当比例是「仓内同名歧义」，那才是唯一可能新增函数级目标的缺口
（因为 DISPATCHES_TO 能把歧义解析成多个实现）。

本脚本零模型调用，只读快照，分类 unresolved 的成因。
"""
from __future__ import annotations

import argparse
import ast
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
from flowgraph import _dotted, iter_calls
from src.config.paths import PATHS

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def classify(repo, symbol, name):
    """复刻 resolve() 的分支，但区分「歧义」与「不存在」。"""
    effective = name
    if name.startswith("self.") and symbol.kind == "method":
        cls = repo.symbols[symbol.owner]
        effective = f"{cls.name}.{name.removeprefix('self.')}"
    local = repo.lookup.get((symbol.path, effective), [])
    if len(local) == 1:
        return "unique_local"
    if len(local) > 1:
        return "ambiguous_local"
    if "." not in effective:
        return "absent_no_dot"
    matches = repo.qualified.get(effective, set())
    if len(matches) == 1:
        return "unique_global"
    if len(matches) > 1:
        return "ambiguous_global"
    # 点号名字未命中：可能是接收者未知的实例方法，也可能纯外部
    tail = effective.rsplit(".", 1)[-1]
    if any(name_.endswith("." + tail) for _, name_ in repo.lookup):
        return "receiver_unknown"
    return "external"


def analyse(connection, iid, snapshot, repo_name, commit):
    repo = Repository(connection, snapshot, repo_name, commit)
    try:
        buckets = Counter()
        ambiguity = defaultdict(int)
        per_file_cache = {}
        for path, text in repo.source.items():
            try:
                tree = ast.parse(text, filename=path)
                per_file_cache[path] = tree
            except SyntaxError:
                continue

        for sid, sym in repo.symbols.items():
            if sym.kind not in ("function", "method"):
                continue
            tree = per_file_cache.get(sym.path)
            if tree is None:
                continue
            node = next((n for n in ast.walk(tree)
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and n.lineno == sym.start), None)
            if node is None:
                continue
            for call in iter_calls(node.body):
                name = _dotted(call.func)
                if not name:
                    buckets["no_name"] += 1
                    continue
                kind = classify(repo, sym, name)
                buckets[kind] += 1
                if kind == "ambiguous_global":
                    effective = name
                    if name.startswith("self.") and sym.kind == "method":
                        cls = repo.symbols[sym.owner]
                        effective = f"{cls.name}.{name.removeprefix('self.')}"
                    ambiguity[len(repo.qualified.get(effective, ()))] += 1

        return {"iid": iid, "buckets": dict(buckets),
                "ambiguity_arity": dict(ambiguity),
                "ambiguous_global_total": buckets.get("ambiguous_global", 0),
                "receiver_unknown_total": buckets.get("receiver_unknown", 0),
                "symbols": len(repo.symbols), "files": len(repo.source)}
    finally:
        del repo


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    out = ROOT / "runs/s0-preprocess/017-curaloc-flow-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]
    iids = lite[:args.limit]
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in map(json.loads, PATHS.derived_snapshot_map.open(encoding="utf-8"))
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in map(json.loads, PATHS.issues_jsonl.open(encoding="utf-8"))
              if r["instance_id"] in selected}

    results = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for iid in iids:
            row = analyse(connection, iid, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)

    totals = Counter()
    for row in results:
        totals.update(row["buckets"])
    summary = {"tasks": len(results), "totals": dict(totals),
               "share": {k: round(v / max(1, sum(totals.values())), 4) for k, v in totals.items()},
               "rows": results}
    (out / "diagnose.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print(json.dumps({"totals": summary["totals"], "share": summary["share"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
