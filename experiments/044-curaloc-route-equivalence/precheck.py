"""044 四路能不能删路：等效性检验，不是优效性检验。

## 用户的目的改变了判据（2026-11-19）

> 我做这个不是为了有更好的效果。只是为了减少不必要的路数。

035–043 全部是**优效性**检验（「哪条路更强」）。这个问题是**等效性**的：

> 删掉某一路，融合结果是否**实质上不变**？

两者判据正好相反：

| | 优效性 | 等效性（本轮） |
|---|---|---|
| 原假设 | 两组无差异 | 两组差异**至少**为 Δ |
| 想要的结论 | 显著更好 | 显著**不比 Δ 更差** |
| 失败的样子 | p ≥ 0.05 | p < 0.05 |

故本轮**不能**用「p ≥ 0.05 就算等效」——那只是「没测出差异」，
样本不够时任何两路都「等效」，这会让实验失去意义。

## 正确的做法：等效性检验（TOST 的 McNemar 版）

预先设定一个**不可接受的损失** Δ。对每一路：

1. 算删掉它之后的 gold 差 `d = 删除后的 gold − 保留全部的 gold`（必为负或 0）
2. 用 McNemar 精确检验算**单侧** p：
   `H1: 删除后的真实差异 < −Δ`（即「删了真的亏超过 Δ」）
3. 判据：若该 p < 0.05，说明**能证明亏得超过 Δ**，不能删；
   若 p ≥ 0.05，说明**没能证明亏超过 Δ**，在 Δ 的口径下可删。

**Δ 的取值必须有依据，且必须在读数之前冻结。**

## Δ 怎么定（这次不用猜的）

本轮同时报告**四条删除曲线**，Δ 由用户按业务需要选：

| Δ（gold） | 含义 |
|---|---|
| 0 | 只要有任何损失就不接受（最严） |
| 5 | 可接受约 1.3% 的 gold 损失（372 中 5 个） |
| 10 | 可接受约 2.7% |
| 20 | 可接受约 5.4% |

**四个 Δ 同时报，不预先挑一个。** 这样结论是「在哪个容忍度下能删」，
而不是「我替你定了一个阈值」。

## 两条独立的等价路径（缺一不可）

| 路径 | 做法 | 说明什么 |
|---|---|---|
| **A. 单路删除** | 四路 → 三路，逐个删 | 删掉某一路融合是否不变 |
| **B. 精简融合** | 四路 → 双路 / 单路 / 仅函数序 | 能减到多少路 |

**A 回答「哪一路没用」，B 回答「最少几路够」。** 两个都算才算完整。

## 本轮臂（全部零模型调用）

### A. 单路删除（4 臂）

| 臂 | 保留的路 |
|---|---|
| `A0_four` | R1 R2 R3 R4（对照） |
| `A1_no_content` | R2 R3 R4（删内容 BM25） |
| `A2_no_path` | R1 R3 R4（删路径 BM25） |
| `A3_no_symbol` | R1 R2 R4（删符号命中） |
| `A4_no_prf` | R1 R2 R3（删 PRF） |

### B. 精简融合（5 臂）

| 臂 | 保留的路 |
|---|---|
| `B1_two_cp` | R1 R2（内容 + 路径） |
| `B2_two_cs` | R1 R3（内容 + 符号） |
| `B3_two_ps` | R2 R3（路径 + 符号） |
| `B4_single_content` | R1（仅内容 BM25） |
| `B5_single_symbol` | R3（仅符号命中） |

另加一条**不属四路的对照**：

| 臂 | 含义 |
|---|---|
| `F0_function` | 全仓函数序前 10 个文件（031 的 W2，零检索） |

**`F0` 是关键**：若 `F0` 与四路在 Δ 内等效，则**四路整体可以删**，
不只是删某一路。这比单路消融更激进，但更符合「减少不必要的路数」。

## 口径

- 所有臂过**同一套** `admit()`，取前 `F=10`
- 检索时剔除测试文件（029 已验证）
- RRF `k=60`，等权
- 主指标 `gold_admitted`（372 个 gold）；次要文件层 @1/@3/@10

## 判据（读数之前冻结）

对每个臂、每个 Δ ∈ {0, 5, 10, 20}：

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | McNemar 单侧 p < 0.05（能证明亏超 Δ） | **不能删** |
| 2 | p ≥ 0.05 | 在 Δ 容忍度下**可删** |

**同时报 `complete` 的变化**，因为完���覆盖是比 gold 计数更硬的下界：
若某路删掉后 `complete` 掉了超过 5%，即使 gold 在 Δ 内也应视为不能删。

用法：
    py -3.12 experiments/044-curaloc-route-equivalence/precheck.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from coverage004 import BM25
from curaloc import Repository
from pool import Pool, _is_test_path, issue_terms, tokenize_text
from run import RUNS, issue_batch
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
KS = (1, 3, 5, 10)
RRF_K = 60
PRF_FILES = 5
PRF_TERMS = 10
PATH_REPEAT = 3
F, T = 10, 3
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "arms", "hits", "gold_keys"}

DELETE_ARMS = ("A0_four", "A1_no_content", "A2_no_path", "A3_no_symbol", "A4_no_prf")
SLIM_ARMS = ("B1_two_cp", "B2_two_cs", "B3_two_ps", "B4_single_content", "B5_single_symbol")
EXTRA_ARMS = ("F0_function",)
ARMS = DELETE_ARMS + SLIM_ARMS + EXTRA_ARMS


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


def rrf(rankings, k=RRF_K):
    aggregate = Counter()
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            aggregate[item] += 1.0 / (k + position)
    return [item for item, _ in aggregate.most_common()]


def four_routes(repo, terms):
    """四路文件序，逐字对齐 029 / `src/index/file_index.py`。"""
    paths = list(repo.source)
    index = {path: position for position, path in enumerate(paths)}

    counters, lengths = [], []
    for path in paths:
        tokens = tokenize_text(repo.source[path])
        counters.append(Counter(tokens))
        lengths.append(len(tokens))
    content = BM25(counters, [max(1, length) for length in lengths])
    scores1 = content.score_query(terms)
    r1 = sorted(range(len(paths)), key=lambda i: (-scores1[i], i))

    path_counters = [Counter({t: PATH_REPEAT for t in tokenize_text(p)}) for p in paths]
    path_bm25 = BM25(path_counters, [max(1, PATH_REPEAT * sum(c.values())) for c in path_counters])
    scores2 = path_bm25.score_query(terms)
    r2 = sorted(range(len(paths)), key=lambda i: (-scores2[i], i))

    query = set(terms)
    symbol = [0.0] * len(paths)
    for path, sids in repo.by_file.items():
        position = index.get(path)
        if position is None:
            continue
        for sid in sids:
            symbol[position] += len(set(tokenize_text(repo.symbols[sid].name)) & query)
    r3 = sorted(range(len(paths)), key=lambda i: (-symbol[i], i))

    expanded = list(terms)
    extra = Counter()
    for i in r1[:PRF_FILES]:
        for term, count in counters[i].items():
            if term in query or term not in content.idf:
                continue
            extra[term] += content.idf[term] * count
    expanded.extend(term for term, _ in extra.most_common(PRF_TERMS))
    scores4 = content.score_query(expanded)
    r4 = sorted(range(len(paths)), key=lambda i: (-scores4[i], i))

    return {"R1": [paths[i] for i in r1], "R2": [paths[i] for i in r2],
            "R3": [paths[i] for i in r3], "R4": [paths[i] for i in r4]}


def clean(ranking):
    return [path for path in ranking if not _is_test_path(path)]


def measure(repo, files, gold_keys, gold_files):
    files = list(files)[:F]
    admitted = repo.admit(files)
    keys = {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in admitted
            if repo.symbols[sid].kind in ("function", "method")}
    hit = gold_keys & keys
    return {
        "files": files,
        "gold_admitted": len(hit),
        "complete": bool(gold_keys) and hit == gold_keys,
        "admitted_n": len(admitted),
        "file_hit": {str(k): bool(set(files[:k]) & gold_files) for k in KS},
    }, sorted([list(k) for k in hit])


def function_window(iid, terms, count=F):
    """全仓函数序里首次出现的 count 个不同文件（031 的 W2，不剔测试）。"""
    pool = Pool(iid)
    try:
        pool.build(terms)
        files, seen = [], set()
        for function in pool.functions:
            path = function["path"]
            if path not in seen:
                seen.add(path)
                files.append(path)
                if len(files) >= count:
                    break
        return files
    finally:
        pool.close()
        del pool
        gc.collect()


def analyse(repo, iid, issue_text, gold_files, gold_keys):
    terms = tokenize_text(issue_text)
    routes = four_routes(repo, terms)
    r1, r2, r3, r4 = (clean(routes[n]) for n in ("R1", "R2", "R3", "R4"))

    picks = {
        "A0_four": rrf([r1, r2, r3, r4]),
        "A1_no_content": rrf([r2, r3, r4]),
        "A2_no_path": rrf([r1, r3, r4]),
        "A3_no_symbol": rrf([r1, r2, r4]),
        "A4_no_prf": rrf([r1, r2, r3]),
        "B1_two_cp": rrf([r1, r2]),
        "B2_two_cs": rrf([r1, r3]),
        "B3_two_ps": rrf([r2, r3]),
        "B4_single_content": rrf([r1]),
        "B5_single_symbol": rrf([r3]),
        "F0_function": function_window(iid, terms, F),
    }

    gold = set(gold_files)
    arms, hits = {}, {}
    for name, files in picks.items():
        record, hit_keys = measure(repo, files, gold_keys, gold)
        arms[name] = record
        hits[name] = hit_keys
    return {
        "iid": iid,
        "gold_files": sorted(gold),
        "gold_keys": sorted([list(k) for k in gold_keys]),
        "arms": arms,
        "hits": hits,
        "rss_mb": round(memguard.rss_mb(), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    out = ROOT / "runs/s1-file-selection/044-curaloc-route-equivalence" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "044-curaloc-route-equivalence",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "iids": iids, "ks": list(KS), "rrf_k": RRF_K,
                "prf_files": PRF_FILES, "prf_terms": PRF_TERMS,
                "path_repeat": PATH_REPEAT, "arms": list(ARMS), "f_t": [F, T],
                "delta_grid": [0, 5, 10, 20]}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done = {row["iid"]: row for row in rows(out / "rows.jsonl") if REQUIRED_FIELDS <= set(row)}
    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold functions {sum(len(gold[i].key_set()) for i in iids)}", flush=True)

    memguard.watch(RSS_LIMIT)
    issues, snapshots = issue_batch(pending) if pending else ({}, {})
    started = time.time()
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection, \
            out.joinpath("rows.jsonl").open("a", encoding="utf-8") as sink:
        for number, iid in enumerate(pending, 1):
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                row = analyse(repo, iid, issues[iid]["problem_statement"],
                              gold[iid].gold_files, gold[iid].key_set())
            finally:
                del repo
                gc.collect()
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            done[iid] = row
            if number % 20 == 0 or number == len(pending):
                elapsed = time.time() - started
                print(f"  {number}/{len(pending)} elapsed {elapsed:.0f}s "
                      f"eta {elapsed / number * (len(pending) - number):.0f}s "
                      f"rss {row['rss_mb']:.0f}MB", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    total_keys = sum(len(r["gold_keys"]) for r in records)
    summary = {"tasks": len(records), "gold_functions": total_keys,
               "gold_files": sum(len(r["gold_files"]) for r in records),
               "ks": list(KS), "arms": {}}
    for name in ARMS:
        summary["arms"][name] = {
            "file_hit": {str(k): sum(r["arms"][name]["file_hit"][str(k)] for r in records)
                         for k in KS},
            "gold_admitted": sum(r["arms"][name]["gold_admitted"] for r in records),
            "complete": sum(r["arms"][name]["complete"] for r in records),
            "admitted_n": sum(r["arms"][name]["admitted_n"] for r in records),
        }
    summary["peak_rss_mb"] = max((r["rss_mb"] for r in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {summary['gold_files']} 个 gold 文件 / "
          f"{total_keys} 个 gold 函数 ===")
    print("  {:<20s}{:>6s}{:>6s}{:>6s}{:>7s}{:>10s}{:>9s}".format(
        "arm", "@1", "@3", "@5", "@10", "admitted", "complete"))
    for label, group in (("A. 单路删除", DELETE_ARMS), ("B. 精简融合", SLIM_ARMS),
                         ("对照：不属四路", EXTRA_ARMS)):
        print(f"  --- {label} ---")
        for name in group:
            cell = summary["arms"][name]
            print("  {:<20s}{:>6d}{:>6d}{:>6d}{:>7d}{:>10d}{:>9d}".format(
                name, cell["file_hit"]["1"], cell["file_hit"]["3"],
                cell["file_hit"]["5"], cell["file_hit"]["10"],
                cell["gold_admitted"], cell["complete"]))
    print()
    print("  --- 相对 A0_four 的差 ---")
    base = summary["arms"]["A0_four"]
    for name in ARMS:
        if name == "A0_four":
            continue
        cell = summary["arms"][name]
        print(f"  {name:<20s} gold {cell['gold_admitted'] - base['gold_admitted']:+4d}"
              f"   complete {cell['complete'] - base['complete']:+4d}"
              f"   @1 {cell['file_hit']['1'] - base['file_hit']['1']:+4d}"
              f"   @10 {cell['file_hit']['10'] - base['file_hit']['10']:+4d}")
    print()
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
