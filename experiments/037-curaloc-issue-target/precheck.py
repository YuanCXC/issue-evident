"""037 直接量「issue 与仓库的词面对接度」，验证「纯文本 issue 规则提不出东西」这个假设。

## 为什么重做

036 用正数量 issue 特征（有没有 traceback / .py 路径 / foo()），结论是**全都无区分力**。
但那些都是**形式特征**，不是「能不能对上仓库里的东西」。

用户 2026-11-19 的假设更精确：
> 问题中没有路径等信息，全是纯文本信息，规则就很难提取。

正确的量法不是「issue 里有没有 .py」，而是：

    issue 的词，在**这道题的仓库**里到底能对上多少？

## 六个量（全部零 gold）

对每道题，取 issue 分词后的**唯一词集** Q，在 `Pool` 的仓库里算：

| 量 | 定义 | 意义 |
|---|---|---|
| `hit_ratio` | Q 中在仓库标识符里出现过的比例 | 词面对接度 |
| `hit_ident` | Q 中命中**函数/类名**（qname 分词）的个数 | 有没有直接靶子 |
| `hit_path` | Q 中命中路径段的个数 | 有没有文件线索 |
| `idf_weighted` | 只算高 idf 词的命中率 | 排除停用词虚高 |
| `n_q` | Q 的大小 | issue 词量 |
| `zero_ident` | `hit_ident == 0` | 完全没有函数名线索 |

## 判据（读数之前冻结）

按 `hit_ident` 分三档（0 / 1–2 / ≥3），比较各档的**规则覆盖率**（`covered@50 / gold`）。

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 强档 − 弱档覆盖率 ≥ 20pp | **用户的假设成立**：有没有函数名线索决定规则成败 |
| 2 | 差 10–20pp | 部分成立，可作门控之一 |
| 3 | 差 < 10pp | 假设不成立，规则失效与靶子无关 |
| 4 | `zero_ident` 那些题覆盖率特别低 | 直接支持「纯文本 issue 规则提不出」 |

用法：
    py -3.12 experiments/037-curaloc-issue-target/precheck.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from pool import Pool, _is_test_path, issue_terms, tokenize_text

GATE = ROOT / "runs/curaloc-base/035-curaloc-rule-gate/20261118-gate300/rows.jsonl"
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "hit_ident", "hit_path", "hit_ratio", "n_q"}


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


def analyse(iid, terms):
    pool = Pool(iid)
    try:
        pool.build(terms)
        query = set(terms)

        # 仓库里出现过的所有词元（标识符 + 路径）
        ident_terms = set()
        path_terms = set()
        for function in pool.functions:
            if _is_test_path(function["path"]):
                continue
            ident_terms |= set(tokenize_text(function["qname"]))
            path_terms |= set(tokenize_text(function["path"]))
        body_terms = set()
        for path, counter in zip(pool.paths, pool.counters):
            if _is_test_path(path):
                continue
            body_terms |= set(counter)

        # 文档频率与 idf（用于剔掉 `astropy`/`array`/`data` 这类到处都有的词）
        df = Counter()
        for counter in pool.counters:
            for term in query:
                if term in counter:
                    df[term] += 1
        total_docs = max(1, len(pool.counters))
        idf = {term: math.log(1 + (total_docs - df[term] + 0.5) / (df[term] + 0.5))
               for term in query}

        # **只算稀有词**：df 在仓库里极低的那些才有区分力。
        # 第一版把 `astropy`/`array`/`data` 也算命中，导致 300 题全落入 ≥3 档。
        rare = {term for term in query if df[term] <= max(2, int(0.002 * total_docs))}

        hit_ident = rare & ident_terms
        hit_path = rare & path_terms
        hit_any = rare & (ident_terms | path_terms | body_terms)
        hit_body = rare & body_terms

        return {
            "iid": iid,
            "n_q": len(query),
            "n_rare": len(rare),
            "hit_ident": len(hit_ident),
            "hit_path": len(hit_path),
            "hit_body": len(hit_body),
            "hit_ratio": round(len(hit_any) / max(1, len(rare)), 4),
            "zero_rare": len(rare) == 0,
            "zero_ident": len(hit_ident) == 0,
            "sample_ident": sorted(hit_ident)[:8],
            "sample_rare": sorted(rare)[:10],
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

    out = ROOT / "runs/curaloc-base/037-curaloc-issue-target" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    gate = {row["iid"]: row for row in rows(GATE)}
    iids = sorted(gate)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "037-curaloc-issue-target", "iids": iids, "model_calls": 0}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl")
            if REQUIRED_FIELDS <= set(row)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)}", flush=True)

    memguard.watch(RSS_LIMIT)
    started = time.time()
    for number, iid in enumerate(pending, 1):
        terms, _ = issue_terms(iid)
        row = analyse(iid, terms)
        row["gold"] = gate[iid]["gold"]
        row["rules50"] = gate[iid]["covered"]["50"]
        append(out / "rows.jsonl", row)
        done[iid] = row
        if number % 25 == 0 or number == len(pending):
            elapsed = time.time() - started
            print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                  f"eta {elapsed / number * (len(pending) - number):.0f}s "
                  f"rss {row['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    total = sum(r["gold"] for r in records)

    def rate(group):
        gold = sum(r["gold"] for r in group)
        return sum(r["rules50"] for r in group) / gold if gold else 0.0

    summary = {"tasks": len(records), "gold": total, "tiers": {}}
    print()
    print(f"=== {len(records)} 题 / {total} 个 gold ===")
    print("\n=== 按 hit_ident（issue 词命中函数/类名个数）分档 ===")
    tiers = {"0 个（纯文本）": lambda n: n == 0,
             "1–2 个": lambda n: 1 <= n <= 2,
             "≥3 个": lambda n: n >= 3}
    for label, pred in tiers.items():
        group = [r for r in records if pred(r["hit_ident"])]
        if not group:
            continue
        zero = sum(1 for r in group if r["rules50"] == 0)
        summary["tiers"][label] = {"tasks": len(group), "gold": sum(r["gold"] for r in group),
                                   "rate": round(rate(group), 4), "zero": zero}
        print(f"  {label:14s} {len(group):3d} 题  gold {sum(r['gold'] for r in group):3d}  "
              f"覆盖率 {rate(group):.3f}   完全找不回 {zero:3d} ({zero/len(group):.0%})")

    a = summary["tiers"].get("0 个（纯文本）", {}).get("rate", 0)
    c = summary["tiers"].get("≥3 个", {}).get("rate", 0)
    diff = (c - a) * 100
    print(f"\n  强档 − 弱档 = {diff:+.1f}pp")
    summary["diff_pp"] = round(diff, 2)
    summary["peak_rss_mb"] = max((r["rss_mb"] for r in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
