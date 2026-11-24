"""045 分析：单列表提示词 vs 三视角提示词，并入四路 RRF 后是否等效。

## 为什么单独写分析脚本

045 的 `run.py` 只负责把 300 次模型调用跑完、逐题落盘 `files` 列表。
「这条提名并入四路后能拿到多少 gold」需要重建 `Repository` 并复刻 043 的四路——
这部分与调用耦合会把重跑成本变成 300 次 API 调用，故拆开。

## 两条臂

| 臂 | 提名来源 |
|---|---|
| `T_perspectives` | 012 落盘的三视角回复，三视角**并集**（= 043 的 `M1_nom_union`） |
| `S_single` | 045 新跑的单列表回复，**一条有序列表** |

两者都作为「第 5 路」并入同一四路 RRF，再过同一 `admit()`。

## 判据（与 045 的 run.py 一致，读数前已冻结）

逐 gold McNemar：
- p < 0.05 且 `S` 更好 → 单列表更好
- p < 0.05 且 `S` 更差 → 三视角有价值
- p ≥ 0.05 → **等效**，采用单列表（它不属 CuraLoc 创新）

## 断言

| 断言 | 内容 |
|---|---|
| A1 | `T_perspectives` 的 `gold_admitted` 必须复现 043 `M1_nom_union` 的 297 |
| A2 | 两臂必须过同一 `admit()`、同一个 `F=10` |
| A3 | `S_single` 的题集必须是 `T_perspectives` 的子集（只比同题） |

A1 是跨轮守卫：若复现不了 297，说明四路重建与 043 不一致，全部读数作废。

用法：
    py -3.12 experiments/045-curaloc-model-prompt/analyse.py --run-id <批次名>
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import sqlite3
import sys
from collections import Counter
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
RRF_K, PRF_FILES, PRF_TERMS, PATH_REPEAT = 60, 5, 10, 3
F, T = 10, 3
RSS_LIMIT = 2400
FUNCTIONS = {"function", "method"}
EXPECTED_T = 297  # 043 的 M1_nom_union


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def fmt_p(p):
    return "<0.0001" if p < 0.0001 else f"{p:.4f}"


def rrf(rankings, k=RRF_K):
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


def three_perspective_union(reply):
    """三视角并集（= 043 的 `M1_nom_union` 那一榜）。"""
    parsed = parse_s1(reply)
    union, seen = [], set()
    for perspective in PERSPECTIVES:
        for vote in (parsed.get(perspective) or []):
            if not isinstance(vote, dict) or not isinstance(vote.get("path"), str):
                continue
            path = vote["path"]
            if path not in seen:
                seen.add(path)
                union.append(path)
    return union


def four_routes(repo, terms):
    """四路文件序，逐字对齐 029 / 043。"""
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

    return [[paths[i] for i in r] for r in (r1, r2, r3, r4)]


def clean(ranking):
    return [path for path in ranking if not _is_test_path(path)]


def measure(repo, files, gold_keys):
    files = list(files)[:F]
    admitted = repo.admit(files)
    keys = {(repo.symbols[s].path, repo.symbols[s].name) for s in admitted
            if repo.symbols[s].kind in FUNCTIONS}
    return files, len(admitted), gold_keys & keys


def analyse(iid, issue_text, reply_t, files_s, gold_keys):
    con = sqlite3.connect(PATHS.db, uri=True)
    try:
        snapshot, repo_name, commit = SNAPSHOTS[iid]
        repo = Repository(con, snapshot, repo_name, commit)
    finally:
        con.close()
    try:
        terms = tokenize_text(issue_text)
        four = [clean(r) for r in four_routes(repo, terms)]
        m_t = clean(three_perspective_union(reply_t))
        m_s = clean(list(files_s))

        files_t, n_t, hit_t = measure(repo, rrf(four + [m_t]), gold_keys)
        files_s, n_s, hit_s = measure(repo, rrf(four + [m_s]), gold_keys)

        return {
            "iid": iid,
            "gold_keys": sorted([list(k) for k in gold_keys]),
            "T_perspectives": {"files": files_t, "admitted_n": n_t,
                               "gold_admitted": len(hit_t),
                               "complete": bool(gold_keys) and hit_t == gold_keys,
                               "hits": sorted([list(k) for k in hit_t])},
            "S_single": {"files": files_s, "admitted_n": n_s,
                         "gold_admitted": len(hit_s),
                         "complete": bool(gold_keys) and hit_s == gold_keys,
                         "hits": sorted([list(k) for k in hit_s])},
            "model_lists": {"T": len(m_t), "S": len(m_s)},
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


SNAPSHOTS = {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    out = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt" / args.run_id
    single = {r["iid"]: r for r in rows(out / "rows.jsonl")
              if r.get("status") == "ok" and r.get("files")}
    if not single:
        raise SystemExit("045 尚无有效行")

    baseline = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}
    gold = load_gold(baseline)
    replies = {r["iid"]: r["text"] for r in rows(SOURCE / "requests.jsonl")
               if r.get("stage") == "files" and r.get("status") == "ok"}
    issues, snapshots = issue_batch(sorted(single))

    iids = sorted(iid for iid in single if iid in gold and iid in replies)
    print(f"045 有效行 {len(single)} | 可配对 {len(iids)} | "
          f"gold {sum(len(gold[i].key_set()) for i in iids)}", flush=True)
    for iid in iids:
        SNAPSHOTS[iid] = (snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])

    memguard.watch(RSS_LIMIT)
    records = []
    for number, iid in enumerate(iids, 1):
        records.append(analyse(iid, issues[iid]["problem_statement"], replies[iid],
                               single[iid]["files"], gold[iid].key_set()))
        if number % 20 == 0 or number == len(iids):
            print(f"  {number}/{len(iids)} rss {records[-1]['rss_mb']:.0f}MB", flush=True)
        memguard.check(RSS_LIMIT, iid)

    total = sum(len(r["gold_keys"]) for r in records)
    arm = {}
    for name in ("T_perspectives", "S_single"):
        arm[name] = {
            "gold_admitted": sum(r[name]["gold_admitted"] for r in records),
            "complete": sum(r[name]["complete"] for r in records),
            "admitted_n": sum(r[name]["admitted_n"] for r in records),
            "model_list_med": sorted(r["model_lists"][name[0]] for r in records)[len(records) // 2],
        }
    # 逐 gold McNemar
    b = c = 0
    for r in records:
        ht = {tuple(x) for x in r["T_perspectives"]["hits"]}
        hs = {tuple(x) for x in r["S_single"]["hits"]}
        b += len(ht - hs)
        c += len(hs - ht)
    p = mcnemar_exact(b, c)
    # 逐题 complete 的 McNemar
    bt = ct = 0
    for r in records:
        if r["T_perspectives"]["complete"] and not r["S_single"]["complete"]:
            bt += 1
        elif r["S_single"]["complete"] and not r["T_perspectives"]["complete"]:
            ct += 1
    pt = mcnemar_exact(bt, ct)

    print()
    print(f"=== {len(records)} 题 / {total} gold ===")
    print(f"  {'臂':>16s}{'gold_admitted':>15s}{'complete':>10s}{'符号':>10s}{'提名中位':>10s}")
    for name in ("T_perspectives", "S_single"):
        a = arm[name]
        print(f"  {name:>16s}{a['gold_admitted']:>15d}{a['complete']:>10d}"
              f"{a['admitted_n']:>10d}{a['model_list_med']:>10d}")
    print()
    print(f"  逐 gold McNemar：T 独有 {b}，S 独有 {c}，净 {c - b:+d}，p={fmt_p(p)}")
    print(f"  逐题 complete：T 独有 {bt}，S 独有 {ct}，净 {ct - bt:+d}，p={fmt_p(pt)}")
    print()
    if p < 0.05 and c > b:
        verdict = "单列表显著更好，直接采用"
    elif p < 0.05 and c < b:
        verdict = "三视角显著更好，需另找替代"
    else:
        verdict = "两者等效：采用单列表（不属 CuraLoc 创新）"
    print(f"  判定：{verdict}")
    print()
    a1 = arm["T_perspectives"]["gold_admitted"]
    print(f"  A1（复现 043 的 297）：{a1}  {'通过' if a1 == EXPECTED_T else '未通过，需解释'}")

    save(out / "analysis.json", {
        "tasks": len(records), "gold": total, "arms": arm,
        "gold_mcnemar": {"T_only": b, "S_only": c, "p": p},
        "complete_mcnemar": {"T_only": bt, "S_only": ct, "p": pt},
        "verdict": verdict,
        "a1_reproduced_297": a1 == EXPECTED_T,
        "a1_value": a1,
    })
    print(f"\n已写 runs/s1-file-selection/045-curaloc-model-prompt/{args.run_id}/analysis.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
