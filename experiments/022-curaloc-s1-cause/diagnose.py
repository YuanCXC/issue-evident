"""022 诊断：D2 的 82 条「三视角都未提名」，是清单信息不足，还是模型能力不足？

为什么这个问题不能靠推测回答
----------------------------
021 给出 D2 = 82/106（77.4%）。用户的追问是「是不是模型能力太弱」。

至少有三种解释，它们指向**完全不同的下一步**：

  ① 清单结构限制：S1 的输入被降级成「目录: 文件名」，**一个符号名都没有**。
     gold 文件若叫 `__init__.py`（021 实测 13 次）、或与 issue 无词面重叠，
     模型无从知道它相关。→ 该修的是**清单**，不是模型。
  ② 模型能力限制：清单够用，但 8B 模型没能把 issue 与文件关联起来。
     → 该修的是**模型/提示词**。
  ③ 排序限制：文件被提名了，但在 `[:15]` 之外。→ 021 已排除（D1 只有 1 条）。

本轮把 ① 与 ② 分开，用两个**可证伪**的检验：

  检验一（清单信息量）：同一个文件，在「只给路径」与「给符号名」两种清单下，
    它被提名的概率是否不同。若差别大 → ① 成立。
    **但不能重跑模型**（零模型调用边界），故改用代理量：
    文件名与 issue 的词面重叠度，在 D2 与「被提名」两组间的分布差。
  检验二（模型推理能力）：D2 的文件中，有多少在**纯词面检索**（BM25）里排进前 200。
    021 已测 43/82。若一个文件词面能排进前 200 而模型没提名，
    说明信息在 issue 里存在、只是模型没用上 → ② 成立（至少部分成立）。

关键：两个检验各自都不够。**必须做交叉表**——
「词面可检索 ∧ 文件名信息量高」的文件若仍被漏，才是模型能力问题；
「词面不可检索 ∨ 文件名信息量低」的文件被漏，是清单/信息问题。
"""
from __future__ import annotations

import argparse
import gc
import gzip
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/021-curaloc-s1-position")]

import memguard
from curaloc import Repository
from pool import tokenize_text
from src.config.paths import PATHS

SOURCE = "20261116T003720-siliconflow-lite300"
SUMMARY_021 = "20261117-s1pos"
RSS_LIMIT = 1800
POOL_TOP = 200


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


def lexical_overlap(issue_terms, path):
    """文件名（含目录段）与 issue 的词面重叠。只用 issue 与路径，不读 gold。"""
    parts = re.split(r"[^a-z0-9]+", path.lower())
    tokens = {p for p in parts if len(p) >= 3}
    return len(tokens & issue_terms)


def analyse(connection, iid, snapshot, issue, entries, row, reply_text):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        issue_text = (issue.get("problem_statement") or "").lower()
        issue_terms = set(tokenize_text(issue_text))

        # 模型提名集（三视角合并，不排序不截断）
        picked = set()
        text = (reply_text or "").strip()
        for attempt in (text, text.split("\n", 1)[-1].removesuffix("```").strip()):
            try:
                value = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                for perspective in ("ownership", "execution", "enforcement"):
                    for vote in (value.get(perspective) or []):
                        if isinstance(vote, dict) and isinstance(vote.get("path"), str):
                            picked.add(vote["path"])
                break

        # BM25 池排名（前 200）
        pool_rank = {}
        with gzip.open(ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz",
                       "rt", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                record = json.loads(line)
                if record["iid"] == iid:
                    for position, entry in enumerate(record["pool"], 1):
                        pool_rank.setdefault(entry["path"], position)
                    break

        scoped = list(row.get("scoped_files") or [])
        out = []
        for entry in entries:
            path = entry["path"]
            # 该文件在仓里的规模：文件越大，仅给文件名越难锁定到具体函数
            symbols = [sid for sid in repo.by_file.get(path, ())
                       if repo.symbols[sid].kind in ("function", "method")]
            out.append({
                "iid": iid, "bucket": entry["bucket"], "path": path, "name": entry["name"],
                "nominated": path in picked,
                "in_pool_top200": path in pool_rank,
                "pool_rank": pool_rank.get(path),
                "lexical_overlap": lexical_overlap(issue_terms, path),
                "file_symbols": len(symbols),
                "in_scoped": path in scoped,
                "scoped_rank": (scoped.index(path) + 1) if path in scoped else None,
                "basename": Path(path).name,
                "basename_generic": Path(path).name in
                    {"__init__.py", "models.py", "utils.py", "base.py", "core.py",
                     "common.py", "serializer.py", "query.py", "fields.py", "code.py"},
            })
        return out
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    summary = json.loads((ROOT / "runs/s1-file-selection/021-curaloc-s1-position" / SUMMARY_021 /
                          "summary.json").read_text(encoding="utf-8"))
    by_iid = {r["iid"]: r for r in summary["rows"]}

    baseline_dir = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {r["iid"]: r for r in rows(baseline_dir / "rows.jsonl")
                if r.get("outcome") == "ok"}
    replies = {e["iid"]: e["text"] for e in rows(baseline_dir / "requests.jsonl")
               if e.get("stage") == "files" and e.get("status") == "ok"
               and isinstance(e.get("text"), str)}

    out = ROOT / "runs/s1-file-selection/022-curaloc-s1-cause" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    selected = set(by_iid)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}

    memguard.watch(RSS_LIMIT)
    records = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(sorted(by_iid), 1):
            entries = by_iid[iid]["positions"]
            result = analyse(connection, iid, snapshots[iid], issues[iid], entries,
                             baseline[iid], replies.get(iid))
            records.extend(result)
            print(f"[{position}/{len(by_iid)}] {iid[:34]:34s} entries={len(result)}",
                  flush=True)
            memguard.check(RSS_LIMIT, iid)

    for record in records:
        append(out / "rows.jsonl", record)

    d2 = [r for r in records if r["bucket"] == "D2"]
    other = [r for r in records if r["bucket"] != "D2"]

    def rate(items, key):
        return round(sum(1 for r in items if r[key]) / len(items), 4) if items else None

    summary_out = {
        "total": len(records),
        "buckets": dict(Counter(r["bucket"] for r in records)),
        "d2_vs_other": {
            "d2_in_pool_top200": rate(d2, "in_pool_top200"),
            "other_in_pool_top200": rate(other, "in_pool_top200"),
            "d2_basename_generic": rate(d2, "basename_generic"),
            "other_basename_generic": rate(other, "basename_generic"),
            "d2_lexical_mean": round(sum(r["lexical_overlap"] for r in d2) / len(d2), 2)
            if d2 else None,
            "other_lexical_mean": round(sum(r["lexical_overlap"] for r in other) / len(other), 2)
            if other else None,
            "d2_file_symbols_mean": round(sum(r["file_symbols"] for r in d2) / len(d2), 1)
            if d2 else None,
            "other_file_symbols_mean": round(sum(r["file_symbols"] for r in other) / len(other), 1)
            if other else None,
        },
        # 交叉表：词面可检索 ∧ 文件名不泛化 → 信息充足却仍被漏
        "cross": {
            "d2_pool_and_specific": sum(1 for r in d2
                                        if r["in_pool_top200"] and not r["basename_generic"]),
            "d2_pool_and_generic": sum(1 for r in d2
                                       if r["in_pool_top200"] and r["basename_generic"]),
            "d2_nopool_and_specific": sum(1 for r in d2
                                          if not r["in_pool_top200"]
                                          and not r["basename_generic"]),
            "d2_nopool_and_generic": sum(1 for r in d2
                                         if not r["in_pool_top200"]
                                         and r["basename_generic"]),
        },
        "pool_rank_median_d2": (sorted(r["pool_rank"] for r in d2
                                       if r["pool_rank"])[len([r for r in d2
                                                               if r["pool_rank"]]) // 2]
                                if any(r["pool_rank"] for r in d2) else None),
        "rows": records,
    }
    (out / "summary.json").write_text(
        json.dumps(summary_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary_out.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
