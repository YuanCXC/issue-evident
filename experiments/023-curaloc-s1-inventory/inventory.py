"""023 预检：把测试文件排除出 S1 清单后，带符号名的清单能否装进上下文。

024 的结论是「S1 实际用的是 grouped（目录: 文件名），不含符号名」。
用户的追问是「是不是静态图构建时就有问题、应该排除一些内容」。

必须先澄清一个区分
------------------
静态图构建（`Repository` 的 symbols/calls/bases 等）**没有**把测试文件排除，
这是对的：图要完整才能算准调用关系。022 发现的问题**不在图**，在
S1 的**提示词清单**——四份候选清单里最省的那份 `grouped` 只有文件名。

但「排除内容」这个直觉指向一个**真实的杠杆**：清单变小 → 换得起带符号名的那版。
本脚本量化这个杠杆，不做别的。

零模型调用。只算 token 估算，不跑模型。
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/021-curaloc-s1-position")]

import memguard
from curaloc import Repository, file_prompt, grouped_paths
from pool import _is_test_path
from src.config.paths import PATHS

CONTEXT = 28672
OUT_FILES = 2304
SOURCE = "20261116T003720-siliconflow-lite300"
SUMMARY_021 = "20261117-s1pos"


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


def view(repo, keep, with_methods=False):
    """复刻 `Repository.views()`，但只保留 `keep` 里的文件。

    `with_methods=True` 对应 `views()` 的第二个产出（含方法名）。
    """
    lines = []
    for path in repo.source:
        if path not in keep:
            continue
        names = []
        for sid in repo.by_file[path]:
            sym = repo.symbols[sid]
            top = sym.owner is None and sym.kind in ("class", "function")
            if (top and sym.kind != "method" and not _is_test_path(path)) or \
               (with_methods and sym.kind == "method"):
                names.append(sym.name)
        lines.append(path + "  " + " ".join(names) if names else path)
    return "\n".join(lines)


def analyse(connection, iid, snapshot, issue, gold_entries):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        issue_text = issue["problem_statement"]
        test_files = {p for p in repo.source if _is_test_path(p)}
        keep = set(repo.source) - test_files
        variants = {
            "view0_all": view(repo, set(repo.source)),
            "view0_nontest": view(repo, keep),
            "view1_nontest": view(repo, keep, with_methods=True),
            "grouped_all": grouped_paths(repo.source),
            "grouped_nontest": grouped_paths(keep),
        }
        sizes = {}
        for name, body in variants.items():
            prompt = file_prompt(issue_text, body)
            tokens = len(prompt) // 4
            sizes[name] = {"tokens": tokens, "fits": tokens + OUT_FILES <= CONTEXT}
        # gold 文件是否被排除
        gold_paths = {e["path"] for e in gold_entries}
        dropped = gold_paths & test_files
        return {
            "iid": iid,
            "files_total": len(repo.source),
            "files_test": len(test_files),
            "files_kept": len(keep),
            "sizes": sizes,
            "gold_paths": len(gold_paths),
            "gold_dropped_as_test": sorted(dropped),
            "rss_mb": round(memguard.rss_mb(), 1),
        }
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

    baseline = {r["iid"]: r for r in rows(ROOT / "baselines/curaloc/runs" / SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    out = ROOT / "runs/s1-file-selection/023-curaloc-s1-inventory" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    selected = set(by_iid)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}

    memguard.watch(1800)
    records = []
    with sqlite3.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(sorted(by_iid), 1):
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             by_iid[iid]["positions"])
            records.append(result)
            print(f"[{position}/{len(by_iid)}] {iid[:34]:34s} "
                  f"v0all={result['sizes']['view0_all']['tokens']:6d} "
                  f"v0nt={result['sizes']['view0_nontest']['tokens']:6d} "
                  f"fits={result['sizes']['view0_nontest']['fits']}", flush=True)
            memguard.check(1800, iid)

    for record in records:
        append(out / "rows.jsonl", record)

    def share(key):
        return round(sum(1 for r in records if r["sizes"][key]["fits"]) / len(records), 4)

    def median(key):
        values = sorted(r["sizes"][key]["tokens"] for r in records)
        return values[len(values) // 2]

    summary_out = {
        "tasks": len(records),
        "median_tokens": {k: median(k) for k in (
            "view0_all", "view0_nontest", "view1_nontest",
            "grouped_all", "grouped_nontest")},
        "fits_share": {k: share(k) for k in (
            "view0_all", "view0_nontest", "view1_nontest",
            "grouped_all", "grouped_nontest")},
        "median_test_files": sorted(r["files_test"] for r in records)[len(records) // 2],
        "median_total_files": sorted(r["files_total"] for r in records)[len(records) // 2],
        "gold_dropped_as_test": sum(len(r["gold_dropped_as_test"]) for r in records),
        "rows": records,
    }
    (out / "summary.json").write_text(
        json.dumps(summary_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary_out.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
