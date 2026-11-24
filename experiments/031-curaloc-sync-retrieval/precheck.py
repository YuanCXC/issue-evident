"""031 同步检索预检：全仓函数序能否同时承担「文件范围」与「读序」。

## 思路来源

用户 2026-11-19 指出 `src-flow.html` 里 S2 是**文件检索与函数检索并列**的两个分支，
且 W2 窗口定义为「全仓函数序里首次出现的 15 个不同文件」——
**函数检索的结果反过来决定文件范围，读序也绑定在函数序上，与 S2 起点无关。**

这直接对上 030 测出的两个缺口：
  L1 的 83 个「文件没被模型提名」→ 函数序不依赖 S1 提名
  L2 的 125 个「起点够不着」    → 全局函数序不依赖 S2 起点

## 本轮只做零调用测量，不实现流程

三个量，逐题落盘：
  1. gold 在**全仓函数序**前 K 的覆盖（K = 10/20/50/100/200/400）
  2. gold 在 **W2 窗口**（函数序首现 15 文件）内的覆盖
  3. gold 在 **W1 窗口**（四路 RRF 前 15 文件）内的覆盖
  4. 上述各口径对 030 的 L2 那 125 个的覆盖（这是本轮的核心问题）

## 口径

- 函数序来自 `pool.Pool(iid).build(issue_terms)`，即本工作区既有实现
- gold 来自 `load_gold()`，`(path, qname)` 372 个
- **必须先核 Pool 的 qname 与 gold 的 qname 同形**，否则读数无效（A2）
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from pool import Pool, _is_test_path, issue_terms
from src.evaluation.gold import load_gold

SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300"
KS = (10, 20, 50, 100, 200, 400)
WINDOW = 15
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "gold", "functions_n", "w2", "w1"}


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


def first_files(order, count):
    """按给定顺序取首次出现的 count 个不同文件。"""
    seen, out = set(), []
    for entry in order:
        path = entry["path"]
        if path not in seen:
            seen.add(path)
            out.append(path)
            if len(out) >= count:
                break
    return out


def analyse(iid, gold_keys):
    pool = Pool(iid)
    try:
        terms, _ = issue_terms(iid)
        pool.build(terms) if not hasattr(pool, "functions") else None
        functions = list(pool.functions)
        nontest = [f for f in functions if not _is_test_path(f["path"])]

        keys = [(f["path"], f["qname"]) for f in functions]
        keys_nontest = [(f["path"], f["qname"]) for f in nontest]
        gold = set(gold_keys)

        # W2：全仓函数序首现 15 文件（HTML 的定义，用 original 序，不剔测试）
        w2_files = first_files(functions, WINDOW)
        # W1：四路 RRF（pool.s0_paths）前 15 文件
        w1_files = list(pool.s0_paths[:WINDOW])

        w2 = set(w2_files)
        w1 = set(w1_files)

        def inside(key_set, files):
            return sorted([list(key) for key in key_set if key[0] in files])

        return {
            "iid": iid,
            "gold": sorted([list(key) for key in gold]),
            "functions_n": len(functions),
            "nontest_n": len(nontest),
            "file_hit_w2": bool(w2 & {key[0] for key in gold}),
            "file_hit_w1": bool(w1 & {key[0] for key in gold}),
            "w2": inside(gold, w2),
            "w1": inside(gold, w1),
            "top": {str(k): sorted([list(key) for key in gold & set(keys[:k])]) for k in KS},
            "top_nontest": {str(k): sorted([list(key) for key in gold & set(keys_nontest[:k])])
                            for k in KS},
            "w2_files": w2_files,
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        pool.close()
        del pool
        gc.collect()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    out = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "031-curaloc-sync-retrieval", "source": str(SOURCE.relative_to(ROOT)),
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "ks": list(KS), "window": WINDOW}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl")
            if REQUIRED_FIELDS <= set(row)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        row = analyse(iid, gold[iid].key_set())
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 20 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    total = sum(len(record["gold"]) for record in records)
    summary = {"tasks": len(records), "gold": total, "ks": list(KS), "window": WINDOW,
               "top": {}, "top_nontest": {},
               "w2": sum(len(record["w2"]) for record in records),
               "w1": sum(len(record["w1"]) for record in records),
               "file_hit_w2": sum(record["file_hit_w2"] for record in records),
               "file_hit_w1": sum(record["file_hit_w1"] for record in records),
               "peak_rss_mb": round(memguard.rss_mb(), 1),
               "wall_s": round(time.time() - started, 1)}
    for arm in ("top", "top_nontest"):
        for k in KS:
            summary[arm][str(k)] = sum(len(record[arm][str(k)]) for record in records)
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {total} 个 gold 函数 ===")
    print(f"  W1 窗口（四路 RRF 前 {WINDOW} 文件） : {summary['w1']:3d}  "
          f"文件命中 {summary['file_hit_w1']}/{len(records)}")
    print(f"  W2 窗口（函数序首现 {WINDOW} 文件）  : {summary['w2']:3d}  "
          f"文件命中 {summary['file_hit_w2']}/{len(records)}")
    print()
    print("  全仓函数序前 K 的 gold 覆盖：")
    print(f"    {'K':>5s}{'原序':>8s}{'剔测试后':>10s}")
    for k in KS:
        print(f"    {k:>5d}{summary['top'][str(k)]:>8d}{summary['top_nontest'][str(k)]:>10d}")
    print()
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
