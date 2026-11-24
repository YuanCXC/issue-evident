"""116 函数级 BM25 字段消融（零模型调用）。

用户 2026-11-24 给定定义：在同一批候选文件内，测量不同函数字段对函数定位的影响。

对照臂  control  复用 112 的 order_global 索引文本 `tokenize_text(qname) × 2 + body`，
                 已知 K=6/8/10/20 = 131/141/153/180，只作复现校验
四个新臂
  body      只用函数体，去掉额外拼接的限定名
  name      只用限定函数名
  signature 只用参数声明与返回类型标注
  doc       只用 docstring

固定条件：同一 issue 查询、同一函数语料范围、同一 BM25 实现与参数（k1=1.2, b=0.75）、
同一测试文件过滤规则（只在窗口选取时剔测试路径，索引范围不变）、同一并列排序规则
(-score, path, qname)。唯一变量是参与索引的文本字段。

缺失字段按空文本处理，函数照常参与排序。若某臂下某函数的所有字段 token 为空，
BM25 得分恒为 0，仍以 (path, qname) 参与并列排序。

度量为函数 Micro Recall@K = 窗口内前 K 个函数的命中数，分母 372 个目标函数。

用法：
  python scripts/2026-11-24-s3-bm25-field-arms.py --limit 5 --outdir scratch/pilot-116
  python scripts/2026-11-24-s3-bm25-field-arms.py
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

import memguard
import pool as P0
import p1_access as P1
from curaloc import Repository

coverage_spec = importlib.util.spec_from_file_location(
    "cov116", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(coverage_spec)
coverage_spec.loader.exec_module(coverage)

# coverage004 的实现，与 pool.py 逐条对齐：BM25、tokenize_text、slice_tokens
cov004_spec = importlib.util.spec_from_file_location(
    "cov004_116", ROOT / "experiments/004-full-coverage-necessity/code/coverage004.py")
coverage004 = importlib.util.module_from_spec(cov004_spec)
cov004_spec.loader.exec_module(coverage004)

eval_spec = importlib.util.spec_from_file_location(
    "eval116", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT_DEFAULT = ROOT / "runs/s3-function-locator/116-text-retrieval-baseline/20261124-field-arms"
KS = (6, 8, 10, 20)
ARMS = ("control", "body", "name", "signature", "doc")

tokenize_text = coverage004.tokenize_text
slice_tokens = coverage004.slice_tokens
BM25 = coverage004.BM25


def ast_fields(repo):
    """(path, start_line) -> (doc_tokens, signature_text)。只统计函数与方法。"""
    out = {}
    for path, text in repo.source.items():
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            doc = ast.get_docstring(node) or ""
            try:
                sig = ast.unparse(node.args)
            except Exception:  # noqa: BLE001
                sig = ""
            if node.returns is not None:
                try:
                    sig += " -> " + ast.unparse(node.returns)
                except Exception:  # noqa: BLE001
                    pass
            out[(path, node.lineno)] = (tokenize_text(doc), sig)
    return out


def build_arm_tokens(meta, line_cache, fields, arm):
    """按臂给每个函数造 token 序列。meta 的次序与 pool.fn_index 一致。"""
    docs, lengths = [], []
    for m in meta:
        if arm == "control":
            body = slice_tokens(line_cache.get(m["path"]) or [], m["start"], m["end"])
            toks = tokenize_text(m["qname"]) * 2 + body
        elif arm == "body":
            toks = slice_tokens(line_cache.get(m["path"]) or [], m["start"], m["end"])
        elif arm == "name":
            toks = tokenize_text(m["qname"])
        elif arm == "signature":
            doc_t, sig = fields.get((m["path"], m["start"]), (None, None))
            toks = tokenize_text(sig) if sig is not None else []
        elif arm == "doc":
            doc_t, sig = fields.get((m["path"], m["start"]), (None, None))
            toks = doc_t if doc_t is not None else []
        else:
            raise ValueError(arm)
        docs.append(Counter(toks))
        lengths.append(len(toks))
    return docs, lengths


def rank_arm(meta, docs, lengths, q_terms):
    bm = BM25(docs, lengths)
    scores = bm.score_query(q_terms)
    order = sorted(range(len(meta)),
                   key=lambda i: (-scores[i], meta[i]["path"], meta[i]["qname"]))
    return order


def window_hits(meta, order, files, targets, ks):
    fset = set(files)
    picks = [(meta[i]["path"], meta[i]["qname"]) for i in order
             if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
    return {str(k): len(set(picks[:k]) & targets) for k in ks}


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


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

    print(f"tasks={len(iids)} arms={list(ARMS)} ks={list(KS)}", flush=True)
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

                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                p0 = w._p0
                meta = p0.fn_index[0]
                line_cache = p0.line_cache
                snapshot = w.snapshot_id

                repo = Repository(conn, snapshot, *identity(conn, snapshot))
                fields = ast_fields(repo)
                del repo
                repo = None
                gc.collect()

                row = {"iid": iid, "n_gold": len(targets), "n_files": len(files),
                       "n_functions_indexed": len(meta)}

                # 112 已落盘的对照读数，用于逐题核对
                row["prior_112_k10"] = r0["cells"]["s1_10_plus"]["hits"]["10"]

                for arm in ARMS:
                    docs, lengths = build_arm_tokens(meta, line_cache, fields, arm)
                    order = rank_arm(meta, docs, lengths, terms)
                    row[arm] = {
                        "hits": window_hits(meta, order, files, targets, KS),
                        "nonzero_scored": sum(1 for d in docs if d),
                    }
                # 同时记下 112 的显式复现：control 应逐题等于 112 的 s1_10_plus
                row["control_matches_112"] = (
                    row["control"]["hits"]["10"] == row["prior_112_k10"])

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


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def analyse(outdir):
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    denom = sum(r["n_gold"] for r in rows)
    summary = {"tasks": len(rows), "gold_functions": denom, "cells": {}}
    for arm in ARMS:
        hits = {str(k): sum(r[arm]["hits"][str(k)] for r in rows) for k in KS}
        summary["cells"][arm] = {
            "hits": hits,
            "micro_recall": {k: round(hits[k] / max(1, denom), 4) for k in hits},
            "tasks_with_any_hit": {
                str(k): sum(1 for r in rows if r[arm]["hits"][str(k)] > 0) for k in KS},
            "nonzero_scored_total": sum(r[arm]["nonzero_scored"] for r in rows),
        }
    summary["control_reproduces_112"] = {
        "tasks_checked": len(rows),
        "tasks_matching": sum(1 for r in rows if r["control_matches_112"]),
    }
    # 每臂对 control 的逐题增减
    paired = {}
    for arm in ARMS[1:]:
        k = "10"
        up = down = same = 0
        for r in rows:
            a, b = r[arm]["hits"][k], r["control"]["hits"][k]
            if a > b:
                up += 1
            elif a < b:
                down += 1
            else:
                same += 1
        paired[arm] = {"up": up, "down": down, "same": same,
                       "delta": sum(r[arm]["hits"][k] - r["control"]["hits"][k] for r in rows),
                       "p": round(exact_p(up, down), 6)}
    summary["paired_vs_control_k10"] = paired
    (outdir / "summary.json").write_bytes(
        (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
