"""019 校准 B：issue 里的关键标识，在仓内以什么形态存在？

动机：`astropy-14365` 的 issue 反复提 `ascii.qdp`，而 gold 是
`astropy/io/ascii/qdp.py::_get_tables_from_qdp_file` 与 `_line_type`（都是私有名）。
我的 `api` 类只收公开名且要求唯一，因此必然漏掉。问题在于：
**这些标识在仓内到底以什么结构出现？** 只有看清形态，才能判断
「接口—实现图」这一类关系有没有可捕获的载体。

本脚本只打印，不下判断。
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
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/019-curaloc-interface-graph"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

from curaloc import Repository
from src.config.paths import PATHS


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def find_registration_calls(repo, needle, limit=20):
    """找参数里含 needle 的调用，打印函数名与实参形态。

    这是「注册式接口」的通用形态：`register_reader('ascii.qdp', QDP, ...)`。
    与装饰器不同，键是**调用实参**，目标可能是类而非具体函数。
    """
    out = []
    for path, text in repo.source.items():
        if needle not in text:
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                        and needle in arg.value:
                    try:
                        callee = ast.unparse(node.func)
                    except Exception:
                        callee = "?"
                    shapes = [type(a).__name__ for a in node.args]
                    names = []
                    for a in node.args:
                        if isinstance(a, ast.Name):
                            names.append(a.id)
                        elif isinstance(a, ast.Attribute):
                            names.append(ast.unparse(a))
                    out.append({"path": path, "line": node.lineno, "callee": callee,
                                "key": arg.value, "arg_shapes": shapes, "arg_names": names,
                                "snippet": ast.unparse(node)[:160]})
                    break
        if len(out) >= limit:
            break
    return out[:limit]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--iid", required=True)
    parser.add_argument("--needles", nargs="+", required=True)
    args = parser.parse_args()

    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] == args.iid}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] == args.iid}
    if args.iid not in snapshots or args.iid not in issues:
        raise SystemExit(f"unknown iid {args.iid}")

    report = {}
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        repo = Repository(connection, snapshots[args.iid], issues[args.iid]["repo"],
                          issues[args.iid]["base_commit"])
        try:
            for needle in args.needles:
                calls = find_registration_calls(repo, needle)
                # 符号表里有没有直接以 needle 命名的东西
                named = [{"name": sym.name, "kind": sym.kind, "path": sym.path}
                         for sym in repo.symbols.values()
                         if needle in sym.name][:10]
                # 哪些文件的源码里含这个字面量
                files = [p for p, t in repo.source.items() if needle in t][:10]
                report[needle] = {"registration_calls": calls, "named_symbols": named,
                                  "files_containing": files}
                print(f"\n===== needle {needle!r} =====")
                print("registration calls:", len(calls))
                for c in calls[:6]:
                    print(f"  {c['path']}:{c['line']} {c['callee']}({', '.join(c['arg_shapes'])})")
                    print(f"    names={c['arg_names']} key={c['key']!r}")
                    print(f"    {c['snippet']}")
                print("named symbols:", named[:6])
                print("files containing:", files[:6])
        finally:
            del repo

    out = ROOT / "runs/s0-preprocess/019-curaloc-interface-graph/20261116-callform"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{args.iid}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
