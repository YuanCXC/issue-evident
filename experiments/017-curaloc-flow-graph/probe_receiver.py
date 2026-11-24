"""017 探针：`receiver_unknown` 究竟长什么样，以及局部类型推断能救回多少。

为什么要先看样本：`classify()` 把「点号名未命中全局限定名、但仓内存在同名尾名」
判为 `receiver_unknown`。这个判据偏宽——`np.array()` 在仓内有 `Class.array` 时
也会落进来。若样本里多数是外部库，则类型推断无收益，不该投入。

本脚本两件事，均零模型调用：
1. 抽样打印 `receiver_unknown` 的调用文本；
2. 对 `name = Class(...)` / 形参注解 / 注解赋值 三种可静态确定的绑定，
   统计「若推出接收者类型，能唯一解析到方法」的比例（**上界**，非最终收益）。
"""
from __future__ import annotations

import argparse
import ast
import json
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

from curaloc import Repository
from flowgraph import SourceCache, _dotted, iter_calls
from src.config.paths import PATHS

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def class_maps(repo):
    """{路径: {类名: sid}}，用于把 `Foo(...)` / 注解 `Foo` 解析成类符号。"""
    by_path = defaultdict(dict)
    for sid, sym in repo.symbols.items():
        if sym.kind != "class":
            continue
        by_path[sym.path][sym.name] = sid
        by_path[sym.path][sym.name.rsplit(".", 1)[-1]] = sid
    return by_path


def resolve_class(repo, classes_in_path, symbol, name):
    """把一个类型名解析成唯一的类 sid。不看 gold，只用符号表。"""
    if not name:
        return None
    head = name.split("[", 1)[0].split(".")[-1]
    local = classes_in_path.get(head)
    if local is not None:
        return local
    matches = set()
    for path, mapping in classes_in_path.items():
        sid = mapping.get(head)
        if sid is not None:
            matches.add(sid)
    return next(iter(matches)) if len(matches) == 1 else None


def method_of(repo, cls_sid, head, seen=None):
    """在类及其基类里找唯一同名方法。"""
    seen = seen or set()
    if cls_sid in seen:
        return None
    seen.add(cls_sid)
    found = []
    for sid in repo.by_file[repo.symbols[cls_sid].path]:
        sym = repo.symbols[sid]
        if sym.owner == cls_sid and sym.name.rsplit(".", 1)[-1] == head:
            found.append(sid)
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        return None
    for base in repo.bases[cls_sid]:
        hit = method_of(repo, base, head, seen)
        if hit is not None:
            return hit
    return None


def infer_bindings(repo, classes_in_path, node, symbol):
    """{局部名: set(类 sid)}，来自赋值调用、注解赋值、形参注解。"""
    types = defaultdict(set)

    for arg in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs):
        if arg.annotation is not None:
            sid = resolve_class(repo, classes_in_path, symbol, ast.unparse(arg.annotation))
            if sid is not None:
                types[arg.arg].add(sid)

    for child in ast.walk(node):
        if isinstance(child, ast.Assign) and isinstance(child.value, ast.Call):
            callee = _dotted(child.value.func)
            if callee and "." not in callee:
                sid = resolve_class(repo, classes_in_path, symbol, callee)
                if sid is not None:
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            types[target.id].add(sid)
        elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            sid = resolve_class(repo, classes_in_path, symbol, ast.unparse(child.annotation))
            if sid is not None:
                types[child.target.id].add(sid)
    return types


def analyse(connection, iid, snapshot, repo_name, commit, samples=6, rng=None):
    rng = rng or random.Random(20261116)
    repo = Repository(connection, snapshot, repo_name, commit)
    try:
        segments = SourceCache(repo.source)
        classes_in_path = class_maps(repo)
        trees = {}
        for path, text in repo.source.items():
            try:
                trees[path] = ast.parse(text, filename=path)
            except SyntaxError:
                continue

        bucket = Counter()
        examples = []
        recoverable = 0
        receiver_total = 0
        recovered_examples = []

        for sid, sym in repo.symbols.items():
            if sym.kind not in ("function", "method"):
                continue
            tree = trees.get(sym.path)
            if tree is None:
                continue
            node = next((n for n in ast.walk(tree)
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and n.lineno == sym.start), None)
            if node is None:
                continue
            types = infer_bindings(repo, classes_in_path, node, sym)

            for call in iter_calls(node.body):
                name = _dotted(call.func)
                if not name or not isinstance(call.func, ast.Attribute):
                    continue
                receiver = _dotted(call.func.value)
                if not receiver or "." in receiver:
                    continue
                if repo.resolve(sym, name) is not None:
                    continue
                bucket["unresolved_attr"] += 1
                candidates = types.get(receiver)
                if not candidates or len(candidates) > 1:
                    continue
                receiver_total += 1
                target = method_of(repo, next(iter(candidates)), call.func.attr)
                if target is None or target == sid:
                    continue
                recoverable += 1
                if len(recovered_examples) < samples:
                    recovered_examples.append({
                        "iid": iid,
                        "receiver": receiver,
                        "class": repo.symbols[next(iter(candidates))].name,
                        "call": segments.segment(sym.path, call)[:120],
                        "resolved_method": repo.symbols[target].name,
                    })
                if len(examples) < samples and rng.random() < 0.02:
                    examples.append({"iid": iid, "text": segments.segment(sym.path, call)[:120]})

        return {"iid": iid, "unresolved_attribute_calls": bucket["unresolved_attr"],
                "receiver_with_unique_type": receiver_total,
                "recoverable_edges": recoverable,
                "samples_unresolved": examples,
                "samples_recovered": recovered_examples}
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
            print(json.dumps({k: v for k, v in row.items() if not k.startswith("samples")},
                             ensure_ascii=False), flush=True)

    total_unres = sum(r["unresolved_attribute_calls"] for r in results)
    total_rec = sum(r["recoverable_edges"] for r in results)
    summary = {
        "tasks": len(results),
        "unresolved_attribute_calls": total_unres,
        "receiver_with_unique_type": sum(r["receiver_with_unique_type"] for r in results),
        "recoverable_edges": total_rec,
        "recover_share_of_unresolved_attr": round(total_rec / max(1, total_unres), 4),
        "rows": results,
    }
    (out / "probe.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
