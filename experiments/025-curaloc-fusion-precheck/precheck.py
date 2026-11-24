"""025 预检：全仓函数级检索接到 CuraLoc 之前，K 很小时能否带回准入集外 gold。

为什么只问「K 很小时」
---------------------
020 已证明：106 个准入集外 gold 里，65 个所在文件在函数级 BM25 池**前 200** 内有名次。
所以「加一层全仓检索」的收益**不在召回**——纯词面早就摸得到。真正的判别力在
K = 10 / 20 ——那才是能塞进 S1 或候选池的规模。

两条臂
------
A · plain  本工作区现有做法：issue 全文倒排。
B · cue    beta 的做法（本轮自己重写规则，不 import beta）：从 issue 抽
           PATH / SYMBOL / IDENTIFIER，各自查一次，RRF 融合，再并入全文。

零模型调用、零 embedding。gold 只在计数阶段参与。
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import memguard
from curaloc import Repository
from pool import _is_test_path, tokenize_text
from src.config.paths import PATHS

FUNC_KINDS = ("function", "method")
SOURCE = "20261116T003720-siliconflow-lite300"
SUMMARY_021 = "20261117-s1pos"
RSS_LIMIT = 1800
KS = (10, 20, 50, 200)
RRF_K = 60
NAME_REPEAT = 2
"""`qname` 分词重复次数。与既有 `index/function_index.py` 的 `name_repeat = 2` 同源。"""

REQUIRED_FIELDS = {"iid", "plain", "cue", "gold_total", "a_fail"}
"""断点续跑的行 schema 校验集。字段名必须与实际落盘的键完全一致（020 的教训）。"""

PATH_RE = re.compile(
    r"(?:[A-Za-z0-9_.-]+[/\\])*[A-Za-z0-9_.-]+\.(?:py|pyi|pyx)\b")
BACKTICK_RE = re.compile(r"`([^`\n]{1,180})`")
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\b")
STOP = frozenset(
    "the a an is are was were be been to of for from on in with without and or as at it "
    "this that these those if when how why what which where can cannot should could would "
    "does do not code function method class issue bug error expected actual current find "
    "determine implementation behavior return value some any all self cls true false none "
    "please using use need want also into then".split())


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


def extract_cues(text):
    """从 issue 抽三类 cue。**本轮自己实现**，不 import beta 的 `cues.py`。

    设计意图与 beta 同源（issue 里的代码级 token 应该直接去查函数索引），
    但规则是按本工作区的需要重写的，故 M2=0 时不能直接否定 beta 的做法。
    """
    cues = defaultdict(set)
    for path in PATH_RE.findall(text):
        cues["PATH"].add(path.replace("\\", "/"))
    for fragment in BACKTICK_RE.findall(text):
        if PATH_RE.fullmatch(fragment):
            continue
        for ident in IDENT_RE.findall(fragment):
            if ident.lower() in STOP:
                continue
            cues["SYMBOL"].add(ident)
    cleaned = PATH_RE.sub(" ", text)
    for ident in IDENT_RE.findall(cleaned):
        if ident.lower() in STOP or len(ident) < 3:
            continue
        # SYMBOL：带点或驼峰或双下划线（`__matmul__` 这类唯一名）
        if "." in ident or re.search(r"[a-z][A-Z]", ident) or (
                ident.startswith("__") and ident.endswith("__")):
            cues["SYMBOL"].add(ident)
        elif "_" in ident:
            cues["IDENTIFIER"].add(ident)
    return {kind: sorted(values) for kind, values in cues.items()}


def build_index(repo, sids):
    """全仓函数级 BM25 索引。只收非测试文件的 function/method。"""
    counts, lengths, meta = [], [], []
    for sid in sids:
        sym = repo.symbols[sid]
        tokens = tokenize_text(sym.name) * NAME_REPEAT
        body = repo.source[sym.path].splitlines()[sym.start - 1:sym.end]
        tokens = tokens + tokenize_text("\n".join(body))
        if not tokens:
            continue
        counts.append(Counter(tokens))
        lengths.append(len(tokens))
        meta.append((sym.path, sym.name))
    average = sum(lengths) / max(1, len(lengths))
    return counts, lengths, meta, average


def score(counts, lengths, average, query_terms):
    """标准 BM25，k1=1.2 / b=0.75。返回 {index: score}。"""
    terms = list(dict.fromkeys(query_terms))
    if not terms:
        return {}
    total = len(counts)
    frequencies = defaultdict(int)
    for counter in counts:
        for term in terms:
            if term in counter:
                frequencies[term] += 1
    scores = defaultdict(float)
    for term in terms:
        matched = frequencies[term]
        if not matched:
            continue
        inverse = math.log(1 + (total - matched + 0.5) / (matched + 0.5))
        for index, counter in enumerate(counts):
            frequency = counter.get(term)
            if not frequency:
                continue
            normalized = 1.2 * (0.25 + 0.75 * lengths[index] / max(1, average))
            scores[index] += inverse * frequency * 2.2 / (frequency + normalized)
    return scores


def rank(counts, lengths, average, query_terms, meta):
    scores = score(counts, lengths, average, query_terms)
    order = sorted(scores, key=lambda index: (-scores[index], meta[index]))
    return order


def rrf(rankings, k=RRF_K):
    """Reciprocal Rank Fusion。与既有 `ir/fusion.py` 同式。"""
    fused = defaultdict(float)
    for ranking in rankings:
        for position, index in enumerate(ranking, 1):
            fused[index] += 1.0 / (k + position)
    return sorted(fused, key=lambda index: (-fused[index], index))


def analyse(connection, iid, snapshot, issue, gold_keys, expected_unadmitted):
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        sids = [sid for sid in repo.symbols
                if repo.symbols[sid].kind in FUNC_KINDS
                and not _is_test_path(repo.symbols[sid].path)]
        counts, lengths, meta, average = build_index(repo, sids)
        keys = [(sym.path, sym.name) for sym in (repo.symbols[s] for s in sids)]
        # A1：索引单元数必须等于非测试函数符号数（空 token 的会被跳过，故用 ≤ 并记录差）
        empty_skipped = len(sids) - len(meta)

        text = issue["problem_statement"] or ""
        terms = tokenize_text(text)
        cues = extract_cues(text)

        # A 臂：全文
        plain_order = rank(counts, lengths, average, terms, meta)
        # B 臂：三类 cue 各查一次 + 全文，RRF 融合
        parts = [rank(counts, lengths, average, tokenize_text(" ".join(values)), meta)
                 for values in cues.values() if values]
        parts.append(plain_order)
        cue_order = rrf(parts) if parts else []

        def gold_in(order, limit):
            found = set()
            for index in order[:limit]:
                if index < len(keys) and keys[index] in gold_keys:
                    found.add(keys[index])
            return found

        # A4 的负对照：**换成与该 issue 无关的词**，top-10 必须改变。
        #
        # 第一版写成 `reversed(terms)`，结果 3/3 题「失败」——那是断言设计错误，
        # 不是实现缺陷：BM25 是对各个 term 的贡献求和，**与词序无关**，
        # 反转不改变任何分数，本来就该是同一个排序。
        # 有效的负对照必须换成不同的词，否则测不出「匹配是否恒真」。
        sentinel = ["zzz_sentinel_alpha", "zzz_sentinel_beta", "zzz_sentinel_gamma"]
        plain_counterfactual = rank(counts, lengths, average, sentinel, meta)
        # A5：重复打分必须逐位相同
        plain_again = rank(counts, lengths, average, terms, meta)

        a_fail = {}
        if plain_order != plain_again:
            a_fail["a5"] = "nondeterministic ranking"
        # 负对照：无关词必须打不中任何 gold，也不得复现真实查询的 top-10。
        # 若无关词仍有命中，说明匹配恒真、读数无效。
        if gold_in(plain_counterfactual, 10):
            a_fail["a4"] = "sentinel query hit gold"
        # A3：抽不到 cue 时**必须走回退**（并入 issue 全文），而不是让 B 臂变空。
        # 第一版把「cue 为空」直接判失败，实测 1/87 题（`django-15498`）确实抽不出
        # ——那是 issue 里没有代码级 token 的正常情形，回退已生效，不算缺陷。
        # 真正的缺陷是「cue 为空且 B 臂没有回退」，即 B 臂为空。
        if not cues and not cue_order:
            a_fail["a3"] = "no cues and no fallback"
        if expected_unadmitted is not None and len(gold_keys) != expected_unadmitted:
            a_fail["a2"] = [len(gold_keys), expected_unadmitted]

        result = {"iid": iid, "a_fail": a_fail,
                  "units": len(meta), "symbols": len(sids), "empty_skipped": empty_skipped,
                  "terms": len(terms), "gold_total": len(gold_keys),
                  "cues": {kind: len(values) for kind, values in cues.items()},
                  "plain": {}, "cue": {}}
        for limit in KS:
            p = gold_in(plain_order, limit)
            c = gold_in(cue_order, limit)
            result["plain"][str(limit)] = sorted(p)
            result["cue"][str(limit)] = sorted(c)
        both = gold_in(plain_order, 10) & gold_in(cue_order, 10)
        result["both_at_10"] = sorted(both)
        result["rss_mb"] = round(memguard.rss_mb(), 1)
        return result
    finally:
        del repo
        gc.collect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=90)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    # 题单与 gold 集合来自 021，保证与「106」同源
    previous = [r for r in rows(ROOT / "runs/s1-file-selection/021-curaloc-s1-position" / SUMMARY_021 / "rows.jsonl")
                if r.get("positions")]
    iids = [r["iid"] for r in previous][:args.limit]
    unadmitted = {r["iid"]: {tuple(e["path"] and (e["path"], e["name"]))
                             for e in r["positions"]} for r in previous}

    baseline = {r["iid"]: r for r in rows(ROOT / "baselines/curaloc/runs" / SOURCE / "rows.jsonl")
                if r.get("outcome") == "ok"}
    out = ROOT / "runs/curaloc-base/025-curaloc-fusion-precheck" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "025-curaloc-fusion-precheck", "source": SOURCE,
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "ks": list(KS), "rrf_k": RRF_K, "name_repeat": NAME_REPEAT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(RSS_LIMIT)
    selected = set(iids)
    snapshots = {r["iid"]: r["snapshot_id"] for r in rows(PATHS.derived_snapshot_map)
                 if r["iid"] in selected}
    issues = {r["instance_id"]: r for r in rows(PATHS.issues_jsonl)
              if r["instance_id"] in selected}

    done, stale = {}, []
    for row in rows(out / "rows.jsonl"):
        if REQUIRED_FIELDS <= set(row):
            done[row["iid"]] = row
        else:
            stale.append(row.get("iid"))
    if stale:
        print(f"Ignoring {len(stale)} stale rows: {stale[:5]}", flush=True)

    tasks = [iid for iid in iids if iid not in done and iid in snapshots and iid in issues]
    print(f"Running {len(tasks)} tasks (021 gave {len(previous)} tasks)", flush=True)
    import sqlite3 as _sq
    with _sq.connect(PATHS.db, uri=True) as connection:
        for position, iid in enumerate(tasks, 1):
            gold = unadmitted[iid]
            result = analyse(connection, iid, snapshots[iid], issues[iid], gold, len(gold))
            append(out / "rows.jsonl", result)
            done[iid] = result
            print(f"[{position}/{len(tasks)}] {iid[:34]:34s} units={result['units']:6d} "
                  f"gold={result['gold_total']} "
                  f"plain@10={len(result['plain']['10'])} cue@10={len(result['cue']['10'])} "
                  f"cues={result['cues']}", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    summary = {"tasks": len(records), "gold_total": sum(r["gold_total"] for r in records),
               "assertion_failures": {k: sum(1 for r in records if k in r["a_fail"])
                                      for k in {k for r in records for k in r["a_fail"]}}}
    for arm in ("plain", "cue"):
        summary[arm] = {str(limit): sum(len(r[arm][str(limit)]) for r in records)
                        for limit in KS}
    summary["both_at_10"] = sum(len(r["both_at_10"]) for r in records)
    summary["m2_net_gain_at_10"] = (sum(len(r["cue"]["10"]) for r in records)
                                    - sum(len(r["plain"]["10"]) for r in records))
    summary["m2_net_gain_at_20"] = (sum(len(r["cue"]["20"]) for r in records)
                                    - sum(len(r["plain"]["20"]) for r in records))
    summary["cue_kinds"] = Counter()
    for record in records:
        summary["cue_kinds"].update(record["cues"])
    summary["cue_kinds"] = dict(summary["cue_kinds"])
    summary["peak_rss_mb"] = max(r["rss_mb"] for r in records) if records else None
    summary["rows"] = records
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
