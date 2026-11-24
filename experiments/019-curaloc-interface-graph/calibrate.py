"""019 校准：看接口图里到底有什么，以及 issue 文本里到底有哪些可匹配片段。

动机：收紧「接口必须由仓内代码定义」之后 hits 从 21 掉到 0。有两种可能：
  (a) 过滤正确，这些仓库本来就不用注册键式接口；
  (b) 过滤把真正的注册键一起挡掉了。
不看样本就无法区分，故本脚本只打印，不下判断。
"""
from __future__ import annotations

import argparse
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
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--per-kind", type=int, default=8)
    args = parser.parse_args()

    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))["instance_ids"]
    iids = lite[:args.limit]
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}

    out = ROOT / "runs/s0-preprocess/019-curaloc-interface-graph" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for iid in iids:
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                graph = ifacegraph.build(repo)
                tokens = ifacegraph.issue_tokens(issues[iid]["problem_statement"] or "")
                index = graph.by_key()

                # 各类型抽样：键 + 目标
                per_kind = defaultdict(list)
                for node in graph.nodes:
                    if node.target is None:
                        continue
                    if len(per_kind[node.kind]) < args.per_kind:
                        per_kind[node.kind].append(
                            {"key": node.key[:90], "target": repo.symbols[node.target].name,
                             "evidence": node.evidence})

                # 反向：issue 的片段里有多少能在接口图里找到任何形式的键
                all_keys = set(index)
                back_hit = sorted(tokens["backtick"] & all_keys)
                ident_hit = sorted({k for k in tokens["ident"] if k in all_keys})
                quote_hit = sorted(tokens["quoted"] & all_keys)

                report[iid] = {
                    "stats": graph.stats,
                    "sample_per_kind": dict(per_kind),
                    "issue_backticks": sorted(tokens["backtick"])[:30],
                    "issue_idents_sample": sorted(tokens["ident"])[:40],
                    "matched_backtick": back_hit[:20],
                    "matched_ident": ident_hit[:20],
                    "matched_quoted": quote_hit[:20],
                    "distinct_keys": len(all_keys),
                }
                print(f"[{iid}] {graph.stats} distinct_keys={len(all_keys)} "
                      f"back_hit={len(back_hit)} ident_hit={len(ident_hit)}", flush=True)
            finally:
                del repo

    (out / "calibrate.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({iid: {"stats": v["stats"], "distinct_keys": v["distinct_keys"],
                            "sample_per_kind": v["sample_per_kind"]}
                      for iid, v in report.items()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
