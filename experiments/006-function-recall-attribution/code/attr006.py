"""实验 006 预研：403 道「文件可达、函数未召回全」任务的只读归因。

研究的唯一问题：
    当正确文件已经进入候选池，为什么该文件内的真实修复函数没有成为候选？

五种待检验原因（用户 2026-11-08 提出，本节只做分类统计，不预设结论）：
  R1 函数根本不在索引中        —— 解析失败 / 代码生成 / 符号归属 / 索引覆盖
  R2 函数在索引中但排名很深    —— 该函数在 B1 全局序中的名次、同文件内名次
  R3 同文件大量函数竞争        —— 文件规模、候选排名分布、同职责方法数
  R4 函数身份匹配不一致        —— 限定名、嵌套定义、gold 标注口径
  R5 问题文本无目标函数线索    —— 函数名 / 函数体与 issue 的词面重合

红线：只读 data/、runs/early-probes/002、runs/early-probes/005；不执行仓库代码、不联网、不用补丁内容。

用法：
  python attr006.py --outdir runs/006/<ts>-<hash> --workers 10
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
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
R005 = f"{WS}/runs/early-probes/005/20261108T1504-17693f1"
C004 = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

cov = SourceFileLoader("coverage004", C004).load_module()
tokenize_text = cov.tokenize_text
tokenize_lines = cov.tokenize_lines
slice_tokens = cov.slice_tokens
BM25 = cov.BM25
rrf = cov.rrf

TOP10 = cov.TOP10
K2_FILES = cov.K2_FILES
K_POOL = 200
L = 200
K = 20

_CON = None


def strip_qname(q: str) -> str:
    """限定名归一化：去掉参数、空白、装饰性前缀，只保末段名的小写形式。

    用于判定「身份匹配不一致」——例如 gold 记 `Foo.bar` 而索引记 `bar`，
    或 gold 带 `(a, b)` 而索引不带。归一化后若能命中，就是格式问题而非召回问题。
    """
    s = q.strip()
    if "(" in s:
        s = s.split("(", 1)[0]
    s = s.split(".")[-1] if "." in s else s
    s = re.sub(r"[^A-Za-z0-9_]", "", s)
    return s.lower()


def _init_worker(db_path):
    global _CON
    _CON = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)


def process_one(job):
    """对一道 403 题：定位每个缺失目标为何没进池。"""
    item = job
    iid = item["iid"]
    repo = item["repo"]
    missing = [tuple(x) for x in item["missing"]]
    cur = _CON.cursor()
    t0 = time.time()

    lab = LABELS[iid]
    base = lab["base_commit"]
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

    q_terms = tokenize_text(PS[iid])
    qset = set(q_terms)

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

    # ---- S0 四视图（与 001/004/005 逐条一致）----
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

    # ---- 函数文档（全仓），与 004/005 逐字一致 ----
    fn_meta, fn_counters, fn_tokens = [], [], []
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
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(Counter(toks))
            fn_tokens.append(set(tokenize_text(qn)))
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    bmf = BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    b1_rank = {}
    for pos, i in enumerate(order):
        b1_rank.setdefault((fn_meta[i][0], fn_meta[i][1]), pos + 1)

    # ---- 四路候选池 ----
    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    global_rank = [(fn_meta[i][0], fn_meta[i][1]) for i in order]
    B0 = [x for x in global_rank if x[0] in top10]
    B1 = global_rank
    B2 = [x for x in global_rank if x[0] in top50]
    per_file = {}
    for x in global_rank:
        if x[0] in top10:
            per_file.setdefault(x[0], []).append(x)
    B3 = []
    rr = 0
    while len(B3) < K_POOL and rr < 500:
        added = False
        for p in s0_paths[:TOP10]:
            lst = per_file.get(p)
            if lst and rr < len(lst):
                B3.append(lst[rr])
                added = True
        if not added:
            break
        rr += 1
    lsts = {"B0": B0[:K_POOL], "B1": B1[:K_POOL], "B2": B2[:K_POOL], "B3": B3[:K_POOL]}
    rk = {}
    for name in lsts:
        m = {}
        for pos, k in enumerate(lsts[name]):
            m.setdefault(k, pos + 1)
        rk[name] = m
    # 无上限名次（关键：判定「到底是排名深，还是池深不够」）
    rk_full = {}
    for name, lst in (("B0", B0), ("B1", B1), ("B2", B2), ("B3", B3)):
        m = {}
        for pos, k in enumerate(lst):
            m.setdefault(k, pos + 1)
        rk_full[name] = m
    pool_keys = []
    seen = set()
    for name in ("B0", "B1", "B2", "B3"):
        for k in lsts[name]:
            if k not in seen:
                seen.add(k)
                pool_keys.append(k)

    # ---- 逐缺失目标归因 ----
    keys_all = set((p, q) for p, q, _ in fn_meta)
    sym_by_path = {}
    for p, q, _ in fn_meta:
        sym_by_path.setdefault(p, set()).add(q)
    # 身份匹配宽松表：同 path 下，按 (去空白/去参数/末段名) 归一化比对
    norm_path = {}
    for p, q, _ in fn_meta:
        norm_path.setdefault(p, {}).setdefault(strip_qname(q), []).append(q)
    pool_set = set(pool_keys)
    pool_files = {k[0] for k in pool_keys}
    results = []
    for path, qn in missing:
        in_index = (path, qn) in keys_all
        info = {
            "iid": iid, "path": path, "qname": qn,
            "in_index": in_index,
            "path_file_exists": path in path_to_idx,
            "path_has_units": path in sym_by_path,
            "path_in_pool": path in pool_files,
            "path_in_s0_top10": path in top10,
            "path_in_s0_top50": path in top50,
            "s0_file_rank": (s0_paths.index(path) + 1) if path in path_to_idx else None,
        }
        if not in_index:
            # 身份匹配失败时的宽松比对：同名不同口径？归一化后能否命中？
            cand = norm_path.get(path, {}).get(strip_qname(qn), [])
            info["loose_match"] = cand[:5]
            info["n_units_in_path"] = len(sym_by_path.get(path, ()))
            if not info["path_file_exists"]:
                info["reason"] = "path_not_in_snapshot"
            elif not info["path_has_units"]:
                info["reason"] = "path_has_no_units"
            elif cand:
                info["reason"] = "qname_format_mismatch"
            else:
                info["reason"] = "symbol_not_extracted"
            results.append(info)
            continue

        b1r = b1_rank.get((path, qn))
        same_file = [k for k in global_rank if k[0] == path]
        rank_in_path = None
        for pos, k in enumerate(same_file, 1):
            if k[1] == qn:
                rank_in_path = pos
                break
        best_route = min([rk[n].get((path, qn), 10 ** 9)
                          for n in ("B0", "B1", "B2", "B3")])
        name_toks = set(tokenize_text(qn))
        for j, (p, q, _) in enumerate(fn_meta):
            if p == path and q == qn:
                body_tokens = set(fn_counters[j])
                info["bm25_score"] = round(sf[j], 4)
                info["body_token_hits"] = len(body_tokens & qset)
                info["body_token_count"] = len(body_tokens)
                break
        info.update({
            "b1_rank": b1r,
            "rank_in_path": rank_in_path,
            "n_funcs_in_path": len(same_file),
            "path_rank_in_s0": info["s0_file_rank"],
            "in_pool": (path, qn) in pool_set,
            "best_route_rank": best_route,
            "name_hit": len(name_toks & qset),
            "name_tokens": len(name_toks),
            # 无上限名次：判定「排名深」vs「池深不够」的关键
            "rank_full": {n: rk_full[n].get((path, qn)) for n in ("B0", "B1", "B2", "B3")},
            # 该函数在各路的名次中，最小的是多少（即「最有利的那一路」有多深）
            "best_route_rank_full": min(
                [v for v in (rk_full[n].get((path, qn)) for n in ("B0", "B1", "B2", "B3"))
                 if v is not None] or [10 ** 9]),
            # 文件在 B0（S0 前 10 限定）里的名次：B0 只覆盖 S0 前 10 文件
            "path_in_b0_files": path in top10,
        })
        # 主因分类（互斥，按优先级；阈值为描述性分箱，不做判据）
        # 关键区分：该函数「最有利的那一路」名次 vs 池深 200
        best_full = info["best_route_rank_full"]
        if not info["path_in_s0_top10"]:
            info["reason"] = "file_entry_not_top10"
        elif best_full <= K_POOL:
            # 有一路能在池深内排到它，却没进池 → 实现/口径问题，需重点核查
            info["reason"] = "should_be_in_pool_but_missing"
        elif (rank_in_path or 10 ** 9) <= K:
            # 文件已进前 10、文件内名次也不错，但仍排不进任一池深
            info["reason"] = "same_file_competition"
        else:
            info["reason"] = "deep_in_file"
        results.append(info)

    return {"iid": iid, "repo": repo, "n_missing": len(missing),
            "pool_size": len(pool_keys), "n_functions": len(fn_meta),
            "items": results, "wall_s": round(time.time() - t0, 2)}


LABELS = {}
PS = {}


def _init_full(db_path):
    global _CON, LABELS, PS
    _CON = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        LABELS[d["iid"]] = d
    for line in open(os.path.join(WS, "data/原始数据/SWE-bench/jsonl/test.jsonl"),
                     encoding="utf-8"):
        d = json.loads(line)
        PS[d["instance_id"]] = d.get("problem_statement") or ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    items = []
    for line in open(os.path.join(args.outdir, "tasks403.jsonl"), encoding="utf-8"):
        items.append(json.loads(line))
    items.sort(key=lambda x: x["iid"])
    if args.limit:
        items = items[: args.limit]
    print(f"[main] 403 类任务中待归因 {len(items)} 题", flush=True)

    out = os.path.join(args.outdir, "attr006.jsonl")
    t0 = time.time()
    n = 0
    errs = Counter()
    with Pool(args.workers, initializer=_init_full, initargs=(DB,)) as pool, \
            open(out, "w", encoding="utf-8") as fo:
        for res in pool.imap_unordered(process_one, items, chunksize=2):
            if "error" in res:
                errs[res["error"]] += 1
            fo.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
            n += 1
            if n % 50 == 0 or n == len(items):
                el = time.time() - t0
                print(f"  [{n}/{len(items)}] el={el/60:.1f}m err={dict(errs)}", flush=True)
    print(f"[main] done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)
    print(f"[main] errors: {dict(errs)}", flush=True)


if __name__ == "__main__":
    main()
