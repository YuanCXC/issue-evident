"""L3 取证：102 个「在索引但未进函数检索前 100」的真实函数，到底为什么进不去。

只回答一个问题：**它们在什么位置、被谁挤掉、有没有可利用的线索。**

对每个 L3 目标取：
  * 它自己的全仓 BM25 名次、文件内名次、所在文件函数总数
  * 它所在文件的 S0 名次（文件是否已找到）
  * 它的函数名/函数体与 issue 的词面重合
  * 排在它前面的「同文件其它函数」有多少、前 10 名里有多少是别的文件
  * 它的函数体长度（是否被长函数稀释）

判定口径与 001/004/005/007 完全一致，不引入新检索器。

用法：
  python probe_l3.py --outdir runs/early-probes/007-预研/<ts>-l3probe --workers 10
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import time
from collections import Counter
from importlib.machinery import SourceFileLoader
from multiprocessing import Pool

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
R007 = f"{WS}/runs/early-probes/007-预研/20261108T1651-bottleneck"
C004 = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

cov = SourceFileLoader("coverage004", C004).load_module()
tokenize_text = cov.tokenize_text
tokenize_lines = cov.tokenize_lines
slice_tokens = cov.slice_tokens
BM25 = cov.BM25
rrf = cov.rrf

TOP10 = cov.TOP10
K2_FILES = cov.K2_FILES
DEPTH = 100          # 与 007 的 L3 口径一致

_CON = None
LABELS = {}
PS = {}


def _init(db_path):
    global _CON, LABELS, PS
    _CON = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        LABELS[d["iid"]] = d
    for line in open(TEST, encoding="utf-8"):
        d = json.loads(line)
        PS[d["instance_id"]] = d.get("problem_statement") or ""


def process_one(job):
    iid, targets = job
    lab = LABELS[iid]
    repo = lab["repo"]
    base = lab["base_commit"]
    ps = PS[iid]
    q_terms = tokenize_text(ps)
    qset = set(q_terms)
    cur = _CON.cursor()
    t0 = time.time()

    sid = cur.execute("SELECT snapshot_id FROM snapshots WHERE repo=? AND base_commit=?",
                      (repo, base)).fetchone()[0]

    files = cur.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'", (sid,)).fetchall()
    units = cur.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e ON e.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')", (sid,)).fetchall()
    if not files:
        return {"iid": iid, "error": "no_py_files"}

    paths, file_counters, file_lengths, path_counters, line_cache = [], [], [], [], {}
    units_by_path = {}
    for path, pj in units:
        units_by_path.setdefault(path, []).append(json.loads(pj))
    for path, pj in files:
        try:
            content = json.loads(pj).get("content") or ""
        except Exception:
            continue
        if not content:
            continue
        rows_ln = tokenize_lines(content)
        if not rows_ln:
            continue
        paths.append(path)
        line_cache[path] = rows_ln
        file_counters.append(Counter(t for _, toks in rows_ln for t in toks))
        file_lengths.append(sum(len(toks) for _, toks in rows_ln))
        path_counters.append(Counter(tokenize_text(path)))
    if not paths:
        return {"iid": iid, "error": "no_text"}

    path_to_idx = {p: i for i, p in enumerate(paths)}

    # ---- S0 文件序（与 004/005/007 一致）----
    bm1 = BM25(file_counters, file_lengths)
    s1 = bm1.score_query(q_terms)
    rank1 = sorted(range(len(paths)), key=lambda i: (-s1[i], i))
    bm2 = BM25([Counter({t: 3 * c for t, c in pc.items()}) for pc in path_counters],
               [max(1, 3 * sum(pc.values())) for pc in path_counters])
    s2 = bm2.score_query(q_terms)
    rank2 = sorted(range(len(paths)), key=lambda i: (-s2[i], i))
    sym_score = [0.0] * len(paths)
    for path, u_list in units_by_path.items():
        i = path_to_idx.get(path)
        if i is None:
            continue
        for u in u_list:
            toks = set(tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym_score[i] += len(toks & qset)
    rank3 = sorted(range(len(paths)), key=lambda i: (-sym_score[i], i))
    prf = list(q_terms)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in file_counters[i].items():
            if t in qset or t not in bm1.idf:
                continue
            extra[t] += bm1.idf[t] * c
    prf.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf)
    rank4 = sorted(range(len(paths)), key=lambda i: (-s4[i], i))
    s0_paths = [paths[i] for i in rrf([rank1, rank2, rank3, rank4])]
    s0_rank_of = {p: i + 1 for i, p in enumerate(s0_paths)}

    # ---- 函数文档 + BM25 全局序 ----
    fn_meta, fn_counters, fn_body, fn_name = [], [], [], []
    for path, u_list in units_by_path.items():
        rows_ln = line_cache.get(path)
        if not rows_ln:
            continue
        for u in u_list:
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                continue
            body = slice_tokens(rows_ln, s, e)
            qn = u.get("qualified_name") or u.get("symbol") or ""
            toks = tokenize_text(qn) * 2 + body
            if not toks:
                continue
            fn_meta.append((path, qn))
            fn_counters.append(Counter(toks))
            fn_body.append(set(body))
            fn_name.append(set(tokenize_text(qn)))
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    bmf = BM25(fn_counters, [max(1, sum(c.values())) for c in fn_counters])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    rank_of = {}
    for pos, i in enumerate(order, 1):
        rank_of.setdefault(fn_meta[i], pos)
    top100 = [fn_meta[i] for i in order[:DEPTH]]
    top100_set = set(top100)
    top10_set = set(fn_meta[i] for i in order[:10])

    # 文件内名次
    by_file = {}
    for pos, i in enumerate(order, 1):
        by_file.setdefault(fn_meta[i][0], []).append(fn_meta[i])
    rank_in_file = {}
    for p, lst in by_file.items():
        for k, key in enumerate(lst, 1):
            rank_in_file[key] = k

    idx_of = {fn_meta[i]: i for i in range(len(fn_meta))}
    out_items = []
    for path, qn in targets:
        key = (path, qn)
        i = idx_of.get(key)
        if i is None:
            continue
        r_all = rank_of.get(key)
        r_file = rank_in_file.get(key)
        n_in_file = len(by_file.get(path, []))
        body = fn_body[i]
        name = fn_name[i]
        # 排在它前面、且同文件的函数有多少
        ahead_same_file = sum(1 for k in top100[:(r_all - 1)] if k[0] == path) if r_all <= DEPTH else None
        # 前 10 名里有多少来自别的文件
        top10_other_files = sum(1 for k in list(top10_set) if k[0] != path)
        # 前 100 里同文件有几个
        in100_same_file = sum(1 for k in top100_set if k[0] == path)
        out_items.append({
            "path": path, "qname": qn,
            "rank_global": r_all,
            "rank_in_file": r_file,
            "n_funcs_in_file": n_in_file,
            "file_s0_rank": s0_rank_of.get(path),
            "file_in_s0_top10": (s0_rank_of.get(path, 10 ** 9) <= TOP10),
            "file_in_s0_top50": (s0_rank_of.get(path, 10 ** 9) <= K2_FILES),
            "bm25_score": round(sf[i], 4),
            "body_token_count": len(body),
            "body_hits": len(body & qset),
            "name_token_count": len(name),
            "name_hits": len(name & qset),
            "in_top100_same_file": in100_same_file,
            "ahead_same_file_in_top100": ahead_same_file,
            "top10_from_other_files": top10_other_files,
            "n_files_in_snapshot": len(paths),
            "n_functions_total": len(fn_meta),
        })

    return {"iid": iid, "repo": repo, "n_targets": len(targets),
            "items": out_items, "wall_s": round(time.time() - t0, 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    # 从 007 的审计结果里挑出 L3 目标
    jobs_map = {}
    for line in open(os.path.join(R007, "bottleneck_lite300.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if "error" in r:
            continue
        tg = []
        for k, v in r["stage"].items():
            if v == "L3_not_in_candidate_pool":
                p, q = k.split("\x00")
                tg.append((p, q))
        if tg:
            jobs_map[r["iid"]] = tg

    jobs = sorted(jobs_map.items())
    total = sum(len(v) for v in jobs_map.values())
    print(f"[main] L3 目标：{total} 个，分布在 {len(jobs)} 题", flush=True)

    out = os.path.join(args.outdir, "l3probe.jsonl")
    t0 = time.time()
    n = 0
    errs = Counter()
    with Pool(args.workers, initializer=_init, initargs=(DB,)) as pool, \
            open(out, "w", encoding="utf-8") as fo:
        for res in pool.imap_unordered(process_one, jobs, chunksize=2):
            if "error" in res:
                errs[res["error"]] += 1
            fo.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
            n += 1
            if n % 20 == 0 or n == len(jobs):
                el = time.time() - t0
                print(f"  [{n}/{len(jobs)}] el={el/60:.1f}m err={dict(errs)}", flush=True)
    print(f"[main] done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)
    print(f"[main] errors: {dict(errs)}", flush=True)


if __name__ == "__main__":
    main()
