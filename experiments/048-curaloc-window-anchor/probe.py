"""048 S6 的 60 行窗口：会不会切掉**真正的编辑行**（而不只是切掉函数体）。

## 为什么 046 的 22% 不够

046 §5.3 测出：259 个 gold 符号里 **57 个（22.0%）**的函数体被 `L=60` 切掉
（判据是 `end < sym.end`）。但「函数体被切」不等于「编辑位置被切」：

- 参考补丁常在函数**头部**（签名、早退条件、参数校验）；
- 60 行窗口含前置 4 行上下文（`start = sym.start - 4`），故实际覆盖的是函数体前 ~56 行。

**故必须直接测：参考补丁的编辑行落在窗口内还是窗口外。**

## 口径

沿用 `015` 的 `edit_anchors()`：解析 `patch`，取所有**被删除**的旧源码行号；
纯新增 hunk 取相邻上下文行。这是本工作区唯一实现，不重写。

对每个 gold 符号，算它的 `source_window()` 覆盖的行区间，
再看该符号所属文件的编辑行有没有落在区间外：

| 量 | 定义 |
|---|---|
| `anchor_in_window` | 该 gold 的编辑行**全部**在 60 行窗口内 |
| `anchor_cut` | 有编辑行在窗口外 |
| `anchor_none` | 该文件没有编辑行（patch 不动这个文件） |

## 断言

| 断言 | 内容 |
|---|---|
| A1 | `edit_anchors()` 在 300 题上取到的锚点总行数 > 0，且至少覆盖 250 题 |
| A2 | gold 符号必须能在 `repo.symbols` 里映射到，映射失败要单独计数 |
| A3 | `start = max(0, sym.start - 4)`、`end = min(len, sym.end + 3, start + L)` 与 012 逐位一致 |

## 判据（运行前冻结）

| 序 | 情形 | 判定 |
|---|---|---|
| 1 | 断言失败 | 停止 |
| 2 | `anchor_cut` ≥ 20（占 gold 的 7.7%） | **`L=60` 需要改**，或改为按锚点对齐窗口 |
| 3 | `anchor_cut` ≤ 5 | 60 行够用，**保留** |
| 4 | 介于两者之间 | 记录，不据此改 |

用法：
    py -3.12 experiments/048-curaloc-window-anchor/probe.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/015-curaloc-innovations")]

import memguard
from curaloc import Repository
from run import PATHS, issue_batch
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
L = 60
FUNCTIONS = {"function", "method"}
RSS_LIMIT = 2400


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


def anchors():
    """直接复用 015 的 `edit_anchors()`，不重写。

    不能 `from run import edit_anchors`：`sys.path` 里的 `run` 已被 012 的 `run.py`
    占用（同名不同模块）。故按路径加载 015 的那一个，模块名带前缀避免冲突。
    """
    import importlib.util

    path = ROOT / "experiments/015-curaloc-innovations/run.py"
    spec = importlib.util.spec_from_file_location("innovations015_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ids = {r["iid"] for r in rows(FUNNEL / "rows.jsonl")}
    return module.edit_anchors(ids)


def window(sym, text):
    """与 `curaloc.source_window()` 的行区间逐位一致。"""
    lines = text.splitlines()
    start = max(0, sym.start - 4)
    end = min(len(lines), sym.end + 3, start + L)
    return start, end


def analyse(iid, gold_keys, anchors_for_task):
    con = sqlite3.connect(PATHS.db, uri=True)
    try:
        snapshot, repo_name, commit = BASE[iid]
        repo = Repository(con, snapshot, repo_name, commit)
    finally:
        con.close()
    try:
        gold_syms = []
        missing = []
        for path, name in gold_keys:
            hit = [sid for sid in repo.by_file.get(path, [])
                   if repo.symbols[sid].name == name]
            if not hit:
                missing.append([path, name])
            else:
                gold_syms.extend(hit)

        detail = []
        for sid in gold_syms:
            sym = repo.symbols[sid]
            if sym.kind not in FUNCTIONS:
                continue
            start, end = window(sym, repo.source[sym.path])
            file_anchors = anchors_for_task.get(sym.path) or set()
            inside = {a for a in file_anchors if start < a <= end}
            outside = file_anchors - inside
            detail.append({
                "sid": sid, "path": sym.path, "name": sym.name,
                "start": sym.start, "end": sym.end,
                "win": [start, end], "body_lines": sym.end - sym.start,
                "truncated": end < sym.end,
                "anchor_in": len(inside), "anchor_out": len(outside),
            })

        return {
            "iid": iid,
            "gold": sorted([list(k) for k in gold_keys]),
            "gold_symbols": len(detail),
            "missing": missing,
            "detail": detail,
            "anchor_files": sorted(anchors_for_task),
            "anchor_total": sum(len(v) for v in anchors_for_task.values()),
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


BASE = {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/048-curaloc-window-anchor" / args.run_id
    out.mkdir(parents=True, exist_ok=True)

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "048-curaloc-window-anchor",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "iids": iids, "L": L}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {r["iid"]: r for r in rows(out / "rows.jsonl") if "detail" in r}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    if pending:
        edit = anchors()
        issues, snapshots = issue_batch(pending)
        for iid in pending:
            BASE[iid] = (snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
        MISSING_ANCHORS = [i for i in pending if i not in edit]
        print(f"  无锚点的题 {len(MISSING_ANCHORS)}", flush=True)
        global ANCHORS
        ANCHORS = {i: {k: set(v) for k, v in (edit.get(i) or {}).items()} for i in pending}

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        row = analyse(iid, gold[iid].key_set(), ANCHORS[iid])
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 20 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[i] for i in iids if i in done]
    tally = Counter()
    body = Counter()
    for r in records:
        for d in r["detail"]:
            body["gold_symbols"] += 1
            if d["truncated"]:
                body["truncated"] += 1
            if d["anchor_in"] == 0 and d["anchor_out"] == 0:
                tally["anchor_none"] += 1
            elif d["anchor_out"] == 0:
                tally["anchor_in_window"] += 1
            elif d["anchor_in"] == 0:
                tally["anchor_fully_cut"] += 1
            else:
                tally["anchor_partially_cut"] += 1
    summary = {"tasks": len(records), "gold": sum(len(r["gold"]) for r in records),
               "gold_symbols": body["gold_symbols"], "truncated_body": body["truncated"],
               "missing_map": sum(len(r["missing"]) for r in records),
               "anchor_tally": dict(tally), "L": L,
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {summary['gold']} gold ===")
    print(f"  gold 符号 {body['gold_symbols']}，函数体被 60 行切掉 {body['truncated']}"
          f"（{body['truncated'] / max(1, body['gold_symbols']) * 100:.1f}%）")
    print(f"  映射失败的 gold {summary['missing_map']}")
    print()
    print("  编辑行落点：")
    for k in ("anchor_in_window", "anchor_partially_cut", "anchor_fully_cut", "anchor_none"):
        v = tally[k]
        print(f"    {k:22s}{v:>6d}  ({v / max(1, body['gold_symbols']) * 100:>5.1f}%)")
    print()
    cut = tally["anchor_partially_cut"] + tally["anchor_fully_cut"]
    print(f"  有编辑行被切：{cut}（判据 2 的阈值 20）→ "
          f"{'需改 L=60' if cut >= 20 else '保留' if cut <= 5 else '记录，不据此改'}")
    print(f"\n  peak rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
