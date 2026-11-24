"""Lite 300 定位瓶颈审计（只读，不设计算法）。

严格按用户 2026-11-08 的四个问题执行，不回答问题之外的东西：

  问题1 文件层：300 题中，真实文件分别有多少进入 S0 前 1 / 前 5 / 前 10 / 前 20 / 前 50？
  问题2 函数层：在真实文件已进入前 10 的任务中，真实函数是否全部存在于该文件的函数索引？
  问题3 候选层：当前函数检索前 10 / 20 / 50 / 100 分别覆盖多少真实函数？63 道多函数题单列。
  问题4 定位层：错误来自「文件未找到 / 函数未获取 / 已有候选未深读 / 终端排序丢失」的比例。

问题4 的四类分解定义（互斥，按流程顺序）：
  L1 文件未找到   —— 真实文件未进 S0 前 10
  L2 函数未获取   —— 文件已进前 10，但真实函数不在该文件的函数索引里
  L3 已有候选未深读 —— 函数在索引里，但没进候选池（前 100 / 前 200）
  L4 终端排序丢失 —— 在候选池里，但没进最终 top-10

红线：只读 data/、runs/early-probes/002；不执行仓库代码、不联网、不用补丁内容。
本脚本**不提出任何算法**。

用法：
  python audit_lite300_bottleneck.py --outdir runs/early-probes/007-预研/<ts>-bottleneck --workers 10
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
C004 = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

cov = SourceFileLoader("coverage004", C004).load_module()
tokenize_text = cov.tokenize_text
tokenize_lines = cov.tokenize_lines
slice_tokens = cov.slice_tokens
BM25 = cov.BM25
rrf = cov.rrf

TOP10 = cov.TOP10
K2_FILES = cov.K2_FILES
DEPTHS = (10, 20, 50, 100)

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
    iid, repo, base, q_terms, n_gold_files = job
    lab = LABELS[iid]
    gold = {(p, q) for p, q in lab["targets"]["S1"]}
    gold_files = {p for p, _ in gold}
    cur = _CON.cursor()
    t0 = time.time()

    r = cur.execute("SELECT snapshot_id FROM snapshots WHERE repo=? AND base_commit=?",
                    (repo, base)).fetchone()
    if not r:
        return {"iid": iid, "error": "no_snapshot"}
    sid = r[0]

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
    qset = set(q_terms)

    # ---- S0 四视图 RRF（与 001/004/005 逐条一致）----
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
    s0_rank = rrf([rank1, rank2, rank3, rank4])
    s0_paths = [paths[i] for i in s0_rank]

    # ---- 问题 1：真实文件的 S0 名次 ----
    file_ranks = {}
    for p in gold_files:
        file_ranks[p] = (s0_paths.index(p) + 1) if p in path_to_idx else None
    valid_ranks = [v for v in file_ranks.values() if v]
    best_file_rank = min(valid_ranks) if valid_ranks else None
    all_files_hit = {
        f"{k}": (bool(valid_ranks) and max(valid_ranks) <= k
                 if len(valid_ranks) == len(gold_files) else False)
        for k in (1, 5, 10, 20, 50)
    }

    # ---- 问题 2：真实函数是否在索引里 ----
    key_set = set()
    for path, u_list in units_by_path.items():
        for u in u_list:
            key_set.add((path, u.get("qualified_name") or u.get("symbol") or ""))
    in_index = {f"{p}\x00{q}": ((p, q) in key_set) for p, q in gold}

    files_top10 = set(s0_paths[:TOP10])
    gold_files_in_top10 = gold_files & files_top10
    # 在「已进前 10 的文件」中，真实函数是否都能在索引里找到
    per_file_index = {}
    for p, q in gold:
        per_file_index.setdefault(p, []).append((q, (p, q) in key_set))

    # ---- 问题 3：函数检索各深度覆盖多少真实函数 ----
    fn_meta, fn_counters = [], []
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
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}
    bmf = BM25(fn_counters, [max(1, sum(c.values())) for c in fn_counters])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    global_rank = [fn_meta[i] for i in order]

    cov_by_depth = {}
    for d in DEPTHS:
        top = set(global_rank[:d])
        hit = len(gold & top)
        cov_by_depth[str(d)] = {
            "hit": hit, "n_gold": len(gold),
            "recall": round(hit / len(gold), 4) if gold else 0.0,
            "full": gold.issubset(top),
        }

    # 文件内检索（把范围限制在真实文件）：能否覆盖？
    in_gold_files = [k for k in global_rank if k[0] in gold_files]
    in_file_cov = {}
    for d in (1, 3, 5, 10, 20):
        top = set(in_gold_files[:d])
        hit = len(gold & top)
        in_file_cov[str(d)] = {"hit": hit, "n_gold": len(gold),
                               "full": gold.issubset(top)}

    # ---- 问题 4：四阶段损失（互斥）----
    # 取函数检索前 100 作为「已有候选」的候选池深度代表（与问题 3 对齐）
    pool100 = set(global_rank[:100])
    stage = {}
    for p, q in gold:
        r_ = file_ranks.get(p)
        if r_ is None or r_ > TOP10:
            stage[f"{p}\x00{q}"] = "L1_file_not_found"
        elif (p, q) not in key_set:
            stage[f"{p}\x00{q}"] = "L2_func_not_indexed"
        elif (p, q) not in pool100:
            stage[f"{p}\x00{q}"] = "L3_not_in_candidate_pool"
        else:
            # 在候选池里（前 100），看它是否进最终 top-10
            pos = global_rank.index((p, q)) + 1
            stage[f"{p}\x00{q}"] = ("L4_lost_in_ranking" if pos > 10
                                    else "OK_in_top10")

    return {
        "iid": iid, "repo": repo, "n_gold": len(gold),
        "n_gold_files": len(gold_files), "n_py_files": len(paths),
        "n_functions": len(fn_meta),
        "file_ranks": {f"{k[0]}\x00{k[1]}": v for k, v in file_ranks.items()},
        "best_file_rank": best_file_rank,
        "all_files_in_topk": all_files_hit,
        "gold_files_in_top10": len(gold_files_in_top10) == len(gold_files),
        "in_index": in_index,
        "per_file_index": {p: v for p, v in per_file_index.items()},
        "cov_by_depth": cov_by_depth,
        "in_file_cov": in_file_cov,
        "stage": stage,
        "wall_s": round(time.time() - t0, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    lite_ids = set(json.load(open(LITE, encoding="utf-8"))["instance_ids"])
    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    rows = {}
    for line in open(TEST, encoding="utf-8"):
        d = json.loads(line)
        rows[d["instance_id"]] = d

    jobs = []
    for iid in sorted(lite_ids):
        rec = labels.get(iid)
        if not rec:
            continue
        m = rec["m"]["S1"]
        if m < 1:
            continue                       # m=0 无函数级目标，不进审计
        g = rec["targets"]["S1"]
        src = rows.get(iid)
        if not src or not g:
            continue
        jobs.append((iid, rec["repo"], src["base_commit"],
                     tokenize_text(src.get("problem_statement") or ""),
                     rec["n_gold_files"]))
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"[main] Lite 300 中 m>=1 的题：{len(jobs)}", flush=True)

    out = os.path.join(args.outdir, "bottleneck_lite300.jsonl")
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
            if n % 50 == 0 or n == len(jobs):
                el = time.time() - t0
                print(f"  [{n}/{len(jobs)}] el={el/60:.1f}m err={dict(errs)}", flush=True)
    print(f"[main] done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)
    print(f"[main] errors: {dict(errs)}", flush=True)


if __name__ == "__main__":
    main()
