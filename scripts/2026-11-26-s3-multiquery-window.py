"""124 固定 15 文件窗，只测标题＋章节多查询融合能否在函数层补回目标（零模型调用）。

用户 2026-11-26 指定：

  A · 现有全文 BM25，复用 153 / 180 / 235（@10 / @20 / @50）
  B · 复用已有标题、章节切分与 RRF；沿用 A 的函数索引和 BM25 参数

主看同样 20 个候选能否覆盖更多目标，并报告原第 21–50、51–100、100 之后各新增多少、
挤出多少。@10 看能否直接提高现有基线，@50 看更宽的候选集有没有重排价值。

实现复用 `pool.Pool._multi_order`（历史 §4.26 的 `rrf_section` 档：title + 各 markdown
section，每条子查询取前 40、RRF k=60、权重全 1、在非测试函数子集上重建 BM25），
**不重建 P1World**：先按单查询建一次，再在同一个索引上调用 `_multi_order` 得到 B 序，
两臂共用同一份函数语料与同一套 BM25 参数。

顺带修正 123 的一处口径（用户 2026-11-26 指出）：
  · F1 / F3 / F5 三个独立臂的删除量相加 **不等于** 合并去重后的删除量；
  · 三个臂逐题命中数不变只证明计分没变，推不出「被删函数从未出现在任何一题前 20」。
故本轮逐题额外记录：三个规则**并集**的删除个数，以及这些被删函数落在 A 序前 10 / 前 20
里的个数。

用法：
  python scripts/2026-11-26-s3-multiquery-window.py --limit 5 --outdir scratch/p124
  python scripts/2026-11-26-s3-multiquery-window.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import Counter
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
import multiquery as MQ  # noqa: E402
from curaloc import Repository  # noqa: E402

cov004_spec = importlib.util.spec_from_file_location(
    "cov004_124", ROOT / "experiments/004-full-coverage-necessity/code/coverage004.py")
coverage004 = importlib.util.module_from_spec(cov004_spec)
cov004_spec.loader.exec_module(coverage004)

dedup_spec = importlib.util.spec_from_file_location(
    "d124", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(dedup_spec)
dedup_spec.loader.exec_module(D)

eval_spec = importlib.util.spec_from_file_location(
    "eval124", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/124-multiquery-window/20261126-arms"
KS = (10, 20, 50)
ARMS = ("A", "B")
UNION_RULES = ("zero_overlap", "one_line", "pure_forward")
tokenize_text = coverage004.tokenize_text
slice_tokens = coverage004.slice_tokens


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def forward_flags(repo):
    """(path, start) -> 是否纯转发（115 判据）。"""
    out = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            ok, _k, _w = D.forward_probe(node)
            out[(path, node.lineno)] = bool(ok)
    return out


def bucket(rank):
    if rank is None:
        return "unreachable"
    if rank <= 10:
        return "1-10"
    if rank <= 20:
        return "11-20"
    if rank <= 50:
        return "21-50"
    if rank <= 100:
        return "51-100"
    return ">100"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--outdir")
    ap.add_argument("--iids")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    outdir = Path(args.outdir) if args.outdir else OUT_DEFAULT
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [i for i in iids if i in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [i for i in iids if i not in done]

    print(f"tasks={len(iids)} arms={list(ARMS)} ks={list(KS)} "
          f"level={MQ.DEFAULT_LEVEL} list_top={MQ.LIST_TOP} rrf_k={MQ.RRF_K}", flush=True)
    started = time.monotonic()
    errors = 0
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                qset = set(terms)

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                p0 = w._p0
                meta, cnts, bmf = p0.fn_index
                line_cache = p0.line_cache
                snapshot = w.snapshot_id
                scores = bmf.score_query(terms)
                single_order = sorted(range(len(meta)),
                                      key=lambda i: (-scores[i], meta[i]["path"],
                                                     meta[i]["qname"]))
                # B 序：同一个 Pool 索引与同一套 BM25 参数上做多查询融合
                multi_order, multi_info = p0._multi_order(meta, cnts, single_order, text)

                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                forward = forward_flags(repo)
                start_of = {sid: repo.symbols[sid].start for sid in repo.symbols}
                lookup = {k: list(v) for k, v in repo.lookup.items()}
                repo = None
                gc.collect()

                fset = set(files)

                def window(seq):
                    out = []
                    for i in seq:
                        m = meta[i]
                        if m["path"] not in fset or P0._is_test_path(m["path"]):
                            continue
                        out.append((m["path"], m["qname"]))
                    return out

                a_keys, b_keys = window(single_order), window(multi_order)
                rank_a = {k: pos for pos, k in enumerate(a_keys, 1)}
                rank_b = {k: pos for pos, k in enumerate(b_keys, 1)}

                row = {"iid": iid, "n_gold": len(targets), "n_window": len(a_keys),
                       "n_sub_queries": multi_info["n_sub_queries"],
                       "sub_kinds": multi_info["sub_kinds"],
                       "n_fused_head": multi_info["n_fused_head"],
                       "hits": {arm: {str(k): sum(1 for t in targets
                                                  if (rank_a if arm == "A" else rank_b)
                                                  .get(t, 10 ** 9) <= k)
                                      for k in KS} for arm in ARMS},
                       "gold_in_window": sum(1 for t in targets if t in rank_a)}
                # 新增 / 挤出，按 A 的原窗内名次分桶
                added, evicted = Counter(), Counter()
                for k in KS:
                    topa = {x for x in a_keys[:k]}
                    topb = {x for x in b_keys[:k]}
                    for t in targets:
                        if t in topb and t not in topa:
                            added[f"{k}:{bucket(rank_a.get(t))}"] += 1
                        if t in topa and t not in topb:
                            evicted[f"{k}:{bucket(rank_a.get(t))}"] += 1
                row["added_by_bucket"] = dict(added)
                row["evicted_by_bucket"] = dict(evicted)

                # ---- 123 口径修正：三个规则的**并集**删除量，及被删函数在 A 序里的名次
                # 规则与 123 一致：zero_overlap = 索引 token 与 issue 词项零重合
                # （token = tokenize_text(qname)×2 + body，与 116 control 完全相同）；
                # one_line = 起止行跨度 ≤ 1；pure_forward = 115 判据。
                span_of = {}
                for i in single_order:
                    m = meta[i]
                    span_of[(m["path"], m["qname"])] = (m["start"], m["end"], m["n_tok"])
                union_keys = []
                for key in a_keys:
                    start, end, _ntok = span_of[key]
                    body = slice_tokens(line_cache.get(key[0]) or [], start, end)
                    toks = set(tokenize_text(key[1]) * 2 + body)
                    sids = lookup.get(key) or []
                    sid = sids[0] if len(sids) == 1 else None
                    is_forward = bool(forward.get((key[0], start_of[sid]))) if sid else False
                    if (not (toks & qset)) or (end - start + 1) <= 1 or is_forward:
                        union_keys.append(key)
                row["union_removed"] = len(union_keys)
                row["union_gold_removed"] = sum(1 for k in union_keys if k in targets)
                row["union_in_top10"] = sum(1 for k in union_keys if rank_a[k] <= 10)
                row["union_in_top20"] = sum(1 for k in union_keys if rank_a[k] <= 20)
                row["union_in_top50"] = sum(1 for k in union_keys if rank_a[k] <= 50)
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if repo is not None:
                    del repo
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 10 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    print(f"done {outdir} errors={errors}")
    analyse(outdir)


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    out = {"tasks": len(rows), "gold": sum(r["n_gold"] for r in rows),
           "window_total": sum(r["n_window"] for r in rows)}
    out["sub_queries_median"] = sorted(r["n_sub_queries"] for r in rows)[len(rows) // 2]
    out["fused_head_median"] = sorted(r["n_fused_head"] for r in rows)[len(rows) // 2]
    out["cells"] = {}
    for arm in ARMS:
        hits = {str(k): sum(r["hits"][arm][str(k)] for r in rows) for k in KS}
        out["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(v / max(1, out["gold"]), 4) for k, v in hits.items()},
            "tasks_any": {str(k): sum(1 for r in rows if r["hits"][arm][str(k)] > 0)
                          for k in KS},
        }
    out["paired"] = {}
    for k in KS:
        up = sum(1 for r in rows if r["hits"]["B"][str(k)] > r["hits"]["A"][str(k)])
        down = sum(1 for r in rows if r["hits"]["B"][str(k)] < r["hits"]["A"][str(k)])
        same = sum(1 for r in rows if r["hits"]["B"][str(k)] == r["hits"]["A"][str(k)])
        out["paired"][str(k)] = {"up": up, "down": down, "same": same,
                                 "delta": sum(r["hits"]["B"][str(k)] - r["hits"]["A"][str(k)]
                                              for r in rows),
                                 "p": round(exact_p(up, down), 6)}
    out["added_by_bucket"] = {}
    out["evicted_by_bucket"] = {}
    for k in KS:
        a = Counter()
        e = Counter()
        for r in rows:
            for key, v in r["added_by_bucket"].items():
                if key.startswith(f"{k}:"):
                    a[key.split(":")[1]] += v
            for key, v in r["evicted_by_bucket"].items():
                if key.startswith(f"{k}:"):
                    e[key.split(":")[1]] += v
        out["added_by_bucket"][str(k)] = dict(sorted(a.items()))
        out["evicted_by_bucket"][str(k)] = dict(sorted(e.items()))
    out["union_removed"] = sum(r.get("union_removed") or 0 for r in rows)
    out["union_gold_removed"] = sum(r.get("union_gold_removed") or 0 for r in rows)
    out["union_in_top10"] = sum(r.get("union_in_top10") or 0 for r in rows)
    out["union_in_top20"] = sum(r.get("union_in_top20") or 0 for r in rows)
    out["union_in_top50"] = sum(r.get("union_in_top50") or 0 for r in rows)
    (outdir / "summary.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
