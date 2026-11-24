"""019 诊断：dispatch 类接口为何 0 解析，以及 issue 片段与接口键为何对不上。

两个必须分清的问题：
1. **实现缺陷**：`dispatch` 2,461 个节点解析成功 0 个，若是取值形态不在我的
   `_callee_name` 处理范围内（lambda、方法引用、import 进来的名字），那是我的问题。
2. **真实适用面**：若解析正常而 issue 的片段确实对不上键，那才是本轮的读数。

不看样本无法区分，故本脚本只打印证据。
"""
from __future__ import annotations

import argparse
import ast
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/019-curaloc-interface-graph"),
                str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

from curaloc import Repository
import ifacegraph
from src.config.paths import PATHS


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()

    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]
    iids = lite[:args.limit]
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}

    report = {}
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for iid in iids:
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                shapes = Counter()
                examples = []
                for path, text in repo.source.items():
                    try:
                        tree = ast.parse(text, filename=path)
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                            for value_node in node.value.values:
                                shape = type(value_node).__name__
                                if isinstance(value_node, ast.Name):
                                    found = repo.lookup.get((path, value_node.id), [])
                                    shape = f"Name({len(found)} match)"
                                shapes[shape] += 1
                                if len(examples) < 25:
                                    try:
                                        snippet = ast.unparse(node)[:120]
                                    except Exception:
                                        snippet = ""
                                    examples.append({"path": path, "shape": shape,
                                                     "snippet": snippet})
                graph = ifacegraph.build(repo)
                dispatch = [n for n in graph.nodes if n.kind == "dispatch"]
                resolved = [n for n in dispatch if n.target is not None]

                # issue 片段 vs 全键：看交集大小
                tokens = ifacegraph.issue_tokens(issues[iid]["problem_statement"] or "")
                keys = set(graph.by_key())
                report[iid] = {
                    "value_shapes": dict(shapes.most_common(12)),
                    "examples": examples[:12],
                    "dispatch_nodes": len(dispatch),
                    "dispatch_resolved": len(resolved),
                    "dispatch_sample": [
                        {"key": n.key[:60], "evidence": n.evidence[:90]}
                        for n in dispatch[:10]],
                    "key_count": len(keys),
                    "key_sample": sorted(keys)[:25],
                    "issue_backticks": sorted(tokens["backtick"])[:25],
                    "issue_idents_count": len(tokens["ident"]),
                }
                print(f"[{iid}] dispatch {len(dispatch)} resolved {len(resolved)} "
                      f"keys {len(keys)}", flush=True)
            finally:
                del repo

    out = ROOT / "runs/s0-preprocess/019-curaloc-interface-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "diagnose.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for iid, value in report.items():
        print(f"\n=== {iid} ===")
        print("value shapes:", json.dumps(value["value_shapes"], ensure_ascii=False))
        print("key sample:", value["key_sample"][:12])
        print("issue backticks:", value["issue_backticks"][:12])
        for example in value["examples"][:6]:
            print("  ", example["shape"], "|", example["snippet"][:100])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
