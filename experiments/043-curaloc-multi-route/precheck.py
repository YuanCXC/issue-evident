"""043 把四路扩成多路：模型提名作为第 5/6/7 路，进同一个 RRF。

## 用户的问题（2026-11-19）

> 把四路变为多路融合如何？四路 + 模型提名的三路，或者模型提名一路、两路都可以，
> 怎么最合适？

## 先看清一个结构问题：RRF 的量纲不对等

| 来源 | 每条榜的长度 |
|---|---|
| 四路（R1–R4） | **全仓 .py 文件数**，每题数百到数千 |
| 模型 `ownership` | 中位 **10** 条（p25 8，max 10） |
| 模型 `execution` | 中位 **10** 条 |
| 模型 `enforcement` | 中位 **10** 条 |

RRF 的贡献是 `1/(k + position)`，**与榜长无关，只与名次有关**。故：

| 位置 | 单票贡献 |
|---:|---:|
| 1 | 0.01639 |
| 10 | 0.01429 |
| 100 | 0.00625 |
| 500 | 0.00179 |

**模型第 10 位的票，比四路第 100 位的票还重 2.3 倍。**
把模型三路当三个等权榜加进去，等于给一个只覆盖 30 个候选的来源
额外加权三次。这不是「融合」，是「按名单覆盖度加权」。

本实验必须把这个效应**单独量出来**，否则分不清增益来自「模型判断好」
还是「模型榜短所以票重」。

## 九条臂（全部零模型调用，复用 012 落盘的 S1 回复）

| 臂 | RRF 的输入榜 |
|---|---|
| `M0_four` | R1–R4（四路，现状对照） |
| `M1_nom_union` | R1–R4 + 模型三路**并集**作为 1 榜 |
| `M2_nom_three` | R1–R4 + 模型三路**各 1 榜**（共 7 榜） |
| `M3_nom_votes` | R1–R4 + 1 榜（按票数排序的模型提名） |
| `M4_nom_ownership` | R1–R4 + 仅 `ownership` 1 榜（5 榜） |
| `M5_nom_oe` | R1–R4 + `ownership` + `execution`（6 榜） |
| `M6_four_short` | R1–R4 各**截断到 30**（量纲对齐）+ 模型三路（7 榜） |
| `M7_two_four_two_nom` | 只用 R1、R2（各截断 30）+ 模型 `ownership`、`execution` |
| `M8_nom_front` | 不用 RRF：模型提名的按票数前置，其余按四路序（= 034 的 B2 形态） |

**`M6` 是关键对照**：把四路也截到 30 条，让所有榜量纲一致。
若 `M2` 好而 `M6` 差，说明增益来自「短榜票重」这个假象；
若两者都好，说明模型提名确实提供了独立信息。

## 融合细节（必须写清）

- RRF `k=60`，**所有榜等权**（与 `src/index/file_index.py` 和 029 一致）
- 四路内部沿用 029 的实现（R1 内容 BM25、R2 路径×3、R3 符号命中、R4 PRF）
- 检索时**剔除测试文件**（029 已验证 +27 gold）
- 融合后取前 `F=10`，过**同一套** `admit()`

## 判据（读数之前冻结，且含统计检验）

主指标：`gold_admitted`（372 个 gold）。
次要：文件层 @1/@3/@10。

与 `M0_four` 做配对比较，用 **McNemar 精确检验**
（逐 gold 配对：现状命中而新臂不命中 = b，反之 = c）。

| 序 | 条件 | 判定 |
|---|---|---|
| 1 | 某臂 p < 0.05 且 c > b | 该臂显著优于四路，采用 |
| 2 | 某臂 p < 0.05 且 c < b | 显著更差，排除 |
| 3 | 全部 p ≥ 0.05 | 加模型路无统计支持，四路保持 |

**不用自定阈值。** 041 的教训：只写阈值、不写检验，等于自我裁决。

## 一个已知的天花板

四路 top-50 池里含 283 个 gold 文件，其中模型提名过 227 个（80.2%）。
而四路 top-10 的 3000 个槽位中有 2011 个（67.0%）模型从未提名。

**故「模型路」最多只能影响约 1/3 的前位槽位。** 本实验测的是
「在剩余 1/3 里，模型路能否把 gold 提前」——不能指望它撬动全部。

用法：
    py -3.12 experiments/043-curaloc-multi-route/precheck.py --run-id <批次名> [--limit N]
"""
from __future__ import annotations

import argparse
import gc
import json
import math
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
from curaloc import PERSPECTIVES, Repository
from pool import _is_test_path, tokenize_text
from run import RUNS, issue_batch
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

SOURCE = RUNS / "20261116T003720-siliconflow-lite300"
KS = (1, 3, 5, 10)
RRF_K = 60
PRF_FILES = 5
PRF_TERMS = 10
PATH_REPEAT = 3
SHORT = 30
F, T = 10, 3
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "arms", "gold_keys"}
ARMS = ("M0_four", "M1_nom_union", "M2_nom_three", "M3_nom_votes",
        "M4_nom_ownership", "M5_nom_oe", "M6_four_short", "M7_two_four_two_nom",
        "M8_nom_front")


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
    """Reciprocal Rank Fusion。只看名次，不看分数（各榜量纲不可比）。"""
    aggregate = Counter()
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            aggregate[item] += 1.0 / (k + position)
    return [item for item, _ in aggregate.most_common()]


def parse_s1(text):
    if not isinstance(text, str):
        return {}
    for attempt in (text.strip(), text.strip().split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def model_lists(reply):
    """模型三视角各自的有序去重列表，以及票数序。"""
    parsed = parse_s1(reply)
    lists, votes, first = {}, Counter(), {}
    for perspective in PERSPECTIVES:
        seen, order = set(), []
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path in seen:
                continue
            seen.add(path)
            order.append(path)
            votes[path] += 1
            first.setdefault(path, len(first))
        lists[perspective] = order
    by_votes = sorted(votes, key=lambda p: (-votes[p], first[p]))
    union, seen = [], set()
    for perspective in PERSPECTIVES:
        for path in lists[perspective]:
            if path not in seen:
                seen.add(path)
                union.append(path)
    return lists, by_votes, union


def four_routes(repo, terms):
    """四路文件序，逐字对齐 029 的实现（`src/index/file_index.py`）。"""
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
    }


def analyse(repo, iid, issue_text, reply, gold_files, gold_keys):
    terms = tokenize_text(issue_text)
    routes = four_routes(repo, terms)
    lists, by_votes, union = model_lists(reply)

    r1, r2, r3, r4 = (clean(routes[n]) for n in ("R1", "R2", "R3", "R4"))
    four = [r1, r2, r3, r4]
    short = [route[:SHORT] for route in four]

    m_own = clean(lists["ownership"])
    m_exe = clean(lists["execution"])
    m_enf = clean(lists["enforcement"])
    m_votes = clean(by_votes)
    m_union = clean(union)

    picks = {
        "M0_four": rrf(four),
        "M1_nom_union": rrf(four + [m_union]),
        "M2_nom_three": rrf(four + [m_own, m_exe, m_enf]),
        "M3_nom_votes": rrf(four + [m_votes]),
        "M4_nom_ownership": rrf(four + [m_own]),
        "M5_nom_oe": rrf(four + [m_own, m_exe]),
        "M6_four_short": rrf(short + [m_own, m_exe, m_enf]),
        "M7_two_four_two_nom": rrf([r1[:SHORT], r2[:SHORT], m_own, m_exe]),
    }
    # M8：不用 RRF，模型提名按票数前置，其余按四路序
    seen = set(m_votes)
    picks["M8_nom_front"] = m_votes + [p for p in rrf(four) if p not in seen]

    gold = set(gold_files)
    arms = {name: measure(repo, files, gold_keys, gold) for name, files in picks.items()}

    # 每臂的 gold 命中集合（用于逐 gold 的 McNemar 配对）
    hits = {}
    for name, record in arms.items():
        admitted = repo.admit(record["files"])
        keys = {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in admitted
                if repo.symbols[sid].kind in ("function", "method")}
        hits[name] = sorted([list(k) for k in (gold_keys & keys)])
    return {
        "iid": iid,
        "gold_files": sorted(gold),
        "gold_keys": sorted([list(k) for k in gold_keys]),
        "route_lens": {"R1": len(r1), "model_ownership": len(m_own),
                       "model_union": len(m_union)},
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

    out = ROOT / "runs/s1-file-selection/043-curaloc-multi-route" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    replies = {row["iid"]: row["text"] for row in rows(SOURCE / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold and iid in replies)
    if args.limit:
        iids = iids[:args.limit]

    manifest = {"experiment": "043-curaloc-multi-route",
                "source": str(SOURCE.relative_to(ROOT)), "model_calls": 0,
                "iids": iids, "ks": list(KS), "rrf_k": RRF_K, "short": SHORT,
                "prf_files": PRF_FILES, "prf_terms": PRF_TERMS,
                "path_repeat": PATH_REPEAT, "arms": list(ARMS), "f_t": [F, T]}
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
                row = analyse(repo, iid, issues[iid]["problem_statement"], replies[iid],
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
    print("  {:<22s}{:>6s}{:>6s}{:>6s}{:>7s}{:>10s}{:>9s}".format(
        "arm", "@1", "@3", "@5", "@10", "admitted", "complete"))
    for name in ARMS:
        cell = summary["arms"][name]
        print("  {:<22s}{:>6d}{:>6d}{:>6d}{:>7d}{:>10d}{:>9d}".format(
            name, cell["file_hit"]["1"], cell["file_hit"]["3"],
            cell["file_hit"]["5"], cell["file_hit"]["10"],
            cell["gold_admitted"], cell["complete"]))
    print()
    print(f"  peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
