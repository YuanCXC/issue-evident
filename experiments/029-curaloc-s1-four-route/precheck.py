"""029 S1 第四种文件发现方式：四路 RRF 检索能否替代 CuraLoc 三视角提名。

## 为什么只做 S1

028 已确认：模型提名的价值集中在 @1（134 vs 全文检索 109），
而全文检索的价值在更大的 K（@10 233 vs 226）。两者互补，融合是唯一显著增益。
本轮把「普通全文检索」换成 src/ 的四路 RRF，检验这个互补性是否延伸到结构化检索。

## 五条臂（全部零模型调用）

| 臂 | 文件选择方式 |
|---|---|
| A0 | CuraLoc 原三视角（落盘 `scoped_files[:10]`） |
| A1 | ownership 前 8 + 全仓内容 BM25 补 2 |
| A2 | 四路 RRF 直接取 10 |
| A3 | ownership 前 8 + 四路 RRF 补 2 |
| A4 | 028 的融合方案（`rrf(nominated, plain)[:10]`） |

## 四路 RRF 的定义（逐字对齐 `src/index/file_index.py`）

  R1 content  文件全文 BM25
  R2 path     路径分词 ×3 后 BM25
  R3 symbol   issue 词集 ∩ 文件内符号名的交集计数
  R4 PRF      R1 前 5 文件扩展 10 个高 idf 词后重打分
  融合        RRF(k=60)，四路权重全 1

本脚本**自己实现**，只用本工作区的 `coverage004.BM25` 与 `pool.tokenize_text`，
不 import `src/` 的任何模块（`src/index/` 已于 2026-11-15 重建时删除，不可依赖）。

## 关键：每臂的文件名单都要过同一套 `admit()`

这是本轮与 015 / 028 的根本区别。只看文件命中会漏掉 CuraLoc 的结构性后果：

    top = set(paths[:T])                    # 前 3 个文件 → **全部符号无条件准入**
    paths[:F] 中第 4–10 个文件 → 需 file_imports & top 或 connected(sid) & top

故前 3 名的质量不只影响文件指标，它决定函数准入的机会。

用法：
    py -3.12 experiments/029-curaloc-s1-four-route/precheck.py --run-id <批次名> [--limit N]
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
from curaloc import PERSPECTIVES, Repository, json_object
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
NAME_REPEAT = 2
F, T = 10, 3
RSS_LIMIT = 2400
REQUIRED_FIELDS = {"iid", "arms", "gold_files", "gold_keys"}
BASELINE = ("A0_curaloc",)
ARMS = ("A1_head8_plain2", "A2_rrf10", "A3_head8_rrf2", "A4_fusion")
RAW = tuple(f"{name}_raw" for name in ARMS)
DIAGNOSTIC = ("A0_curaloc_clean",)
"""臂分组。

`BASELINE`  CuraLoc 原样，不动，也不剔测试——它是要被超越的对象，不是被优化的对象。
`ARMS`      主臂，**检索时剔除测试文件**。
`RAW`       主臂的对照版，不剔测试文件。用于**单独量出「剔除」这一步值多少**，
            使剔除本身成为一个有读数的改动，而不是隐含假设。
`DIAGNOSTIC` 原基线如果也剔测试会怎样（解释用，不进判据）。

为什么只在检索层剔、不动 `admit()`：gold 在测试文件上只有 1/6630，
剔除无精度代价；但不碰下游可以让「检索层剔除」与「准入层」两个效应不混在一起。
"""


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
    """Reciprocal Rank Fusion。只看名次，不看分数（四路量纲不可比）。"""
    aggregate = Counter()
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            aggregate[item] += 1.0 / (k + position)
    return [item for item, _ in aggregate.most_common()]


def parse_s1(text):
    if not isinstance(text, str):
        return None
    for attempt in (text.strip(), text.strip().split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def nominations(text):
    """三视角提名并集，保持各视角出现顺序。"""
    parsed = parse_s1(text) or {}
    union, seen = [], set()
    for perspective in PERSPECTIVES:
        for vote in (parsed.get(perspective) or []):
            if isinstance(vote, dict) and isinstance(vote.get("path"), str):
                path = vote["path"]
                if path not in seen:
                    seen.add(path)
                    union.append(path)
    return union


def four_routes(repo, terms):
    """四路 RRF 文件序。逐字对齐 `src/index/file_index.py` 的 `FileIndex.build`。

    差异只有一处，且必须写明：**文件全集取 `repo.source`**（CuraLoc 的
    `materialized_searchable` .py 集合），不另建一份，以保证与 A0 的文件身份一致。
    """
    paths = list(repo.source)
    index = {path: position for position, path in enumerate(paths)}

    # R1：内容 BM25
    counters, lengths = [], []
    for path in paths:
        tokens = tokenize_text(repo.source[path])
        counters.append(Counter(tokens))
        lengths.append(len(tokens))
    content = BM25(counters, [max(1, length) for length in lengths])
    scores1 = content.score_query(terms)
    r1 = sorted(range(len(paths)), key=lambda i: (-scores1[i], i))

    # R2：路径分词 ×3
    path_counters = [Counter({t: PATH_REPEAT for t in tokenize_text(p)}) for p in paths]
    path_bm25 = BM25(path_counters, [max(1, PATH_REPEAT * sum(c.values())) for c in path_counters])
    scores2 = path_bm25.score_query(terms)
    r2 = sorted(range(len(paths)), key=lambda i: (-scores2[i], i))

    # R3：符号命中计数
    query = set(terms)
    symbol = [0.0] * len(paths)
    for path, sids in repo.by_file.items():
        position = index.get(path)
        if position is None:
            continue
        for sid in sids:
            symbol[position] += len(set(tokenize_text(repo.symbols[sid].name)) & query)
    r3 = sorted(range(len(paths)), key=lambda i: (-symbol[i], i))

    # R4：PRF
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

    fused = rrf([[paths[i] for i in route] for route in (r1, r2, r3, r4)])
    return {
        "fused": fused,
        "content": [paths[i] for i in r1],
        "path": [paths[i] for i in r2],
        "symbol": [paths[i] for i in r3],
        "prf": [paths[i] for i in r4],
    }


def fill(head, ranked, count):
    """按 `ranked` 顺序把文件补进 `head`，跳过重复，补齐到 count 个。"""
    result = list(head)
    seen = set(result)
    for path in ranked:
        if len(result) >= count:
            break
        if path not in seen:
            seen.add(path)
            result.append(path)
    return result


def measure(repo, paths, gold_keys):
    """把文件名单过原封不动的 `admit()`，返回文件层与函数层读数。"""
    admitted = repo.admit(paths)
    keys = {(repo.symbols[sid].path, repo.symbols[sid].name) for sid in admitted
            if repo.symbols[sid].kind in ("function", "method")}
    hit = gold_keys & keys
    return {
        "files": list(paths),
        "admitted_n": len(admitted),
        "functions_n": len(keys),
        "gold_admitted": len(hit),
        "complete": bool(gold_keys) and hit == gold_keys,
        "gold_file_in_1": False,
        "test_files_in_10": sum(1 for path in paths[:F] if _is_test_path(path)),
    }


def analyse(repo, iid, issue_text, terms, reply, scoped, gold_files, gold_keys):
    routes = four_routes(repo, terms)
    nominated = nominations(reply)
    ownership = [vote.get("path") for vote in ((parse_s1(reply) or {}).get("ownership") or [])
                 if isinstance(vote, dict) and isinstance(vote.get("path"), str)]
    ownership = list(dict.fromkeys(ownership))

    plain = routes["content"]
    fusion = rrf([nominated, plain]) if nominated else list(plain)

    picks = {}
    picks["A0_curaloc"] = list(scoped[:F])
    picks["A0_curaloc_clean"] = [p for p in scoped[:F] if not _is_test_path(p)]
    picks["A0_curaloc_clean"] = fill(picks["A0_curaloc_clean"],
                                     [p for p in scoped if not _is_test_path(p)], F)

    keep = [p for p in routes["fused"] if not _is_test_path(p)]
    keep_plain = [p for p in plain if not _is_test_path(p)]
    keep_fusion = [p for p in fusion if not _is_test_path(p)]
    head = [p for p in ownership[:8] if not _is_test_path(p)]

    clean = {
        "A1_head8_plain2": fill(head, keep_plain, F),
        "A2_rrf10": keep[:F],
        "A3_head8_rrf2": fill(head, keep, F),
        "A4_fusion": keep_fusion[:F],
    }
    picks.update(clean)

    raw = {
        "A1_head8_plain2_raw": fill(ownership[:8], plain, F),
        "A2_rrf10_raw": routes["fused"][:F],
        "A3_head8_rrf2_raw": fill(ownership[:8], routes["fused"], F),
        "A4_fusion_raw": fusion[:F],
    }
    picks.update(raw)
    gold = set(gold_files)
    arms = {}
    for name, files in picks.items():
        record = measure(repo, files, gold_keys)
        record["gold_file_in_1"] = bool(set(files[:1]) & gold)
        record["gold_file_in_3"] = bool(set(files[:T]) & gold)
        record["gold_file_in_10"] = bool(set(files[:F]) & gold)
        arms[name] = record
    return {
        "iid": iid,
        "gold_files": sorted(gold),
        "gold_keys": sorted([list(key) for key in gold_keys]),
        "routes_top5": {name: order[:5] for name, order in routes.items()},
        "arms": arms,
        "rss_mb": round(memguard.rss_mb(), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    baseline = {row["iid"]: row for row in rows(SOURCE / "rows.jsonl")
                if row.get("outcome") == "ok"}
    replies = {row["iid"]: row["text"] for row in rows(SOURCE / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}
    gold = load_gold(baseline)
    iids = sorted(iid for iid in baseline if iid in gold and iid in replies)
    if args.limit:
        iids = iids[:args.limit]

    out = ROOT / "runs/s1-file-selection/029-curaloc-s1-four-route" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "029-curaloc-s1-four-route", "source": str(SOURCE.relative_to(ROOT)),
                "model_calls": 0, "embedding_calls": 0, "iids": iids, "ks": list(KS),
                "rrf_k": RRF_K, "path_repeat": PATH_REPEAT, "prf_files": PRF_FILES,
                "prf_terms": PRF_TERMS, "baseline": list(BASELINE), "arms": list(ARMS),
                "raw": list(RAW), "diagnostic": list(DIAGNOSTIC), "f_t": [F, T]}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    done, stale = {}, []
    for row in rows(out / "rows.jsonl"):
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows", flush=True)

    pending = [iid for iid in iids if iid not in done]
    print(f"tasks {len(iids)} | pending {len(pending)} | "
          f"gold files {sum(len(gold[i].gold_files) for i in iids)} | "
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
                terms = tokenize_text(issues[iid]["problem_statement"])
                row = analyse(repo, iid, issues[iid]["problem_statement"], terms,
                              replies[iid], baseline[iid].get("scoped_files") or [],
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
    summary = {"tasks": len(records),
               "gold_files": sum(len(record["gold_files"]) for record in records),
               "gold_functions": sum(len(record["gold_keys"]) for record in records),
               "ks": list(KS), "arms": {}}
    for name in BASELINE + ARMS + RAW + DIAGNOSTIC:
        summary["arms"][name] = {
            "file_in_1": sum(record["arms"][name]["gold_file_in_1"] for record in records),
            "file_in_3": sum(record["arms"][name]["gold_file_in_3"] for record in records),
            "file_in_10": sum(record["arms"][name]["gold_file_in_10"] for record in records),
            "gold_admitted": sum(record["arms"][name]["gold_admitted"] for record in records),
            "complete": sum(record["arms"][name]["complete"] for record in records),
            "admitted_n": sum(record["arms"][name]["admitted_n"] for record in records),
            "functions_n": sum(record["arms"][name]["functions_n"] for record in records),
            "test_in_10": sum(record["arms"][name]["test_files_in_10"] for record in records),
        }
    summary["peak_rss_mb"] = max((record["rss_mb"] for record in records), default=None)
    summary["wall_s"] = round(time.time() - started, 1)
    save(out / "summary.json", summary)

    print()
    print(f"=== {len(records)} 题 / {summary['gold_files']} 个 gold 文件 / "
          f"{summary['gold_functions']} 个 gold 函数 ===")
    head = "  {:<22s}{:>6s}{:>6s}{:>7s}{:>9s}{:>9s}{:>9s}{:>8s}".format(
        "arm", "@1", "@3", "@10", "admitted", "complete", "cand", "test@10")
    print(head)
    for label, group in (("CuraLoc 原样（基线）", BASELINE),
                         ("主臂：检索时剔测试文件", ARMS),
                         ("对照：不剔测试文件", RAW),
                         ("诊断：原基线剔测试（不进判据）", DIAGNOSTIC)):
        print(f"  --- {label} ---")
        for name in group:
            cell = summary["arms"][name]
            print("  {:<22s}{:>6d}{:>6d}{:>7d}{:>9d}{:>9d}{:>9d}{:>8d}".format(
                name, cell["file_in_1"], cell["file_in_3"], cell["file_in_10"],
                cell["gold_admitted"], cell["complete"], cell["admitted_n"],
                cell["test_in_10"]))
    print()
    print("  --- 剔除测试这一步单独值多少（主臂 − 对照）---")
    for clean, raw_name in zip(ARMS, RAW):
        a, b = summary["arms"][clean], summary["arms"][raw_name]
        print(f"  {clean:22s} gold_admitted {b['gold_admitted']:3d} → "
              f"{a['gold_admitted']:3d} ({a['gold_admitted'] - b['gold_admitted']:+d})   "
              f"@1 {b['file_in_1']:3d} → {a['file_in_1']:3d}   "
              f"@10 {b['file_in_10']:3d} → {a['file_in_10']:3d}   "
              f"cand {b['admitted_n']:6d} → {a['admitted_n']:6d}")
    print()
    print(f"peaks rss {summary['peak_rss_mb']:.0f}MB wall {summary['wall_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
