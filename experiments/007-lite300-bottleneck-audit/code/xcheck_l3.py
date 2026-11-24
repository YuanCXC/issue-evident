"""L3 交叉归因（只读，不设计算法）。

回答用户 2026-11-08 指定的四个问题中的前三个，并为第四个提供条件损失链：

  问题1 「S0 文件名次 × 文件内函数名次」交叉表（不止 102 个 L3 目标，覆盖全部 372 个真实函数）
  问题2 最强文件优先基线 R4 在这批题上的实际命中与遗漏
  问题3 相同预算 K=20 下，「全仓函数检索」与「文件条件化检索」的逐题差异
  问题4 「候选恢复后」是否还有后续损失（获取 → 深读 → 终端）

红线：
  * 只读 data/、runs/early-probes/002；不执行仓库代码、不联网、不用 patch / test_patch。
  * 本脚本**不提出任何算法**。文件条件化三族排序全部是 004/005 已冻结的定义：
      F{N}  = B0 型：把范围限制在 S0 前 N 个文件，再按全仓函数 BM25 分数排序（004 的 B0）
      FF{N} = R4 型：先按文件最高函数分排文件，再逐文件输出（005 的 R4）
      FR{N} = R5 型：按 S0 文件序轮转分配名额（005 的 R5）
    gold 文件**只**用于 OG（oracle 上界），不进入任何在线方法。

用法：
  python xcheck_l3.py --outdir runs/early-probes/007-预研/<ts>-xcheck --workers 10
"""
from __future__ import annotations

import argparse
import json
import math
import os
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

K_OUT = 20                          # 与 005 完全一致的最终函数预算
NBUDGET = (1, 3, 5, 10, 20)         # 文件预算（S0 前 N 个文件）
DEPTH_L3 = 100                      # 007 的 L3 口径：不在全仓前 100
DEPTH_POOL = 200                    # 007 的候选池口径

ONLINE = ["G"] + [f"{pre}{n}" for n in NBUDGET for pre in ("F", "FF", "FR")]
# 005 冻结方法的逐字复现（同一 U_200 池 + 同一排序规则），用于「不重复造轮子」的对照
R005 = ["R1p", "R4p", "R5p"]
ORACLE = ["FG10", "FG20"]
ALL_M = ONLINE + R005 + ORACLE

K_POOL = 200                     # 与 005 一致
RRF_K_005 = 60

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


def _rr_budget(files_order, by_file_fn, k, keep_paths=None):
    """按给定文件顺序轮转取函数，凑满 k 个。files_order 已排好。

    keep_paths 为允许的文件路径集合（None = 不限制）；注意过滤的是**路径**，
    而非 (path, qname) 键——后者是 §OG 的用法，由调用方用 gold_set 另行处理。
    """
    out = []
    rr = 0
    while len(out) < k and rr < 10000:
        added = False
        for p in files_order:
            if keep_paths is not None and p not in keep_paths:
                continue
            lst = by_file_fn.get(p) or []
            if rr < len(lst):
                out.append(lst[rr])
                added = True
                if len(out) >= k:
                    return out
        if not added:
            break
        rr += 1
    return out


# ---------------------------------------------------------------------------
# 005 冻结选择器的逐字复现（U_200 池 + 相同排序规则，K_OUT=20）
# ---------------------------------------------------------------------------
def build_pool(s0_paths, gkey, sf_of):
    """U_200 = B0|B1|B2|B3（各取前 200，去重后固定顺序）。返回 (keys, ranks, scores)。"""
    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    B0 = [x for x in gkey if x[0] in top10]
    B1 = list(gkey)
    B2 = [x for x in gkey if x[0] in top50]
    per_file = {}
    for x in gkey:
        if x[0] in top10:
            per_file.setdefault(x[0], []).append(x)
    B3, rr = [], 0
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
    for name in ("B0", "B1", "B2", "B3"):
        m = {}
        for pos, k in enumerate(lsts[name]):
            m.setdefault(k, pos + 1)
        rk[name] = m
    keys, seen = [], set()
    for name in ("B0", "B1", "B2", "B3"):
        for k in lsts[name]:
            if k not in seen:
                seen.add(k)
                keys.append(k)
    ranks = [[rk["B0"].get(k, 0), rk["B1"].get(k, 0),
              rk["B2"].get(k, 0), rk["B3"].get(k, 0)] for k in keys]
    scores = [sf_of[k] for k in keys]
    return keys, ranks, scores


def _pool_at(ranks, L):
    return [i for i in range(len(ranks)) if any(0 < r <= L for r in ranks[i])]


def _finalize(ordered, all_idx, k):
    out, seen = [], set()
    for i in ordered:
        if i not in seen:
            seen.add(i)
            out.append(i)
            if len(out) == k:
                return out
    for i in all_idx:
        if i not in seen:
            seen.add(i)
            out.append(i)
            if len(out) == k:
                return out
    return out


def sel_005(kind, keys, ranks, scores, L=K_POOL, k=K_OUT):
    alli = _pool_at(ranks, L)
    if kind == "R1p":                      # 按 B0 名次（= S0 文件序 → 文件内函数序）
        idx = sorted(alli, key=lambda i: (ranks[i][0] or 10 ** 9, i))
        picks = _finalize(idx, alli, k)
    elif kind == "R4p":                    # File-first：先按文件最高函数分排文件，再逐文件输出
        best, order = {}, {}
        for i in alli:
            p = keys[i][0]
            s = scores[i]
            if p not in best or s > best[p]:
                best[p] = s
                order[p] = i
        files = sorted(best, key=lambda p: (-best[p], order[p]))
        by_file = {}
        for i in alli:
            by_file.setdefault(keys[i][0], []).append(i)
        idx = []
        for p in files:
            idx.extend(sorted(by_file[p], key=lambda i: (-scores[i], i)))
        picks = _finalize(idx, alli, k)
    elif kind == "R5p":                    # File-balanced：S0 文件序轮转
        file_first = {}
        for i in alli:
            r0 = ranks[i][0] or 10 ** 9
            cur = file_first.get(keys[i][0])
            if cur is None or r0 < cur:
                file_first[keys[i][0]] = r0
        files = sorted(file_first, key=lambda p: (file_first[p], p))
        by_file = {}
        for i in alli:
            by_file.setdefault(keys[i][0], []).append(i)
        for p in files:
            by_file[p].sort(key=lambda i: (ranks[i][0] or 10 ** 9, i))
        idx, rr = [], 0
        while len(idx) < k and rr < K_POOL:
            added = False
            for p in files:
                lst = by_file[p]
                if rr < len(lst):
                    idx.append(lst[rr])
                    added = True
                    if len(idx) == k:
                        break
            if not added:
                break
            rr += 1
        picks = _finalize(idx, alli, k)
    else:
        raise ValueError(kind)
    return set(keys[i] for i in picks)


def process_one(job):
    iid, repo, base, q_terms, gold_list, n_gold_files = job
    gold = [(p, q) for p, q in gold_list]
    gold_set = set(gold)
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

    paths, file_counters, file_lengths, line_cache = [], [], [], {}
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
    if not paths:
        return {"iid": iid, "error": "no_text"}

    qset = set(q_terms)

    # ---- S0 文件序（与 001/004/005/007 逐条一致）----
    bm1 = BM25(file_counters, file_lengths)
    s1 = bm1.score_query(q_terms)
    rank1 = sorted(range(len(paths)), key=lambda i: (-s1[i], i))
    path_counters = [Counter(tokenize_text(p)) for p in paths]
    bm2 = BM25([Counter({t: 3 * c for t, c in pc.items()}) for pc in path_counters],
               [max(1, 3 * sum(pc.values())) for pc in path_counters])
    s2 = bm2.score_query(q_terms)
    rank2 = sorted(range(len(paths)), key=lambda i: (-s2[i], i))

    path_to_idx = {p: i for i, p in enumerate(paths)}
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

    # ---- 全仓函数序 ----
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
    gkey = [fn_meta[i] for i in order]
    gpos = {k: pos + 1 for pos, k in enumerate(gkey)}

    by_file_fn = {}
    for k in gkey:
        by_file_fn.setdefault(k[0], []).append(k)
    in_file_rank = {}
    for p, lst in by_file_fn.items():
        for k, key in enumerate(lst, 1):
            in_file_rank[key] = k
    best_score = {}
    for pos, k in enumerate(gkey):
        if k[0] not in best_score:
            best_score[k[0]] = sf[order[pos]]

    # ---- 在线方法：只允许看到 S0 文件序 + 函数分，gold 不参与 ----
    sel = {}
    sel["G"] = set(gkey[:K_OUT])
    for n in NBUDGET:
        fset = set(s0_paths[:n])
        fset_ord = s0_paths[:n]
        # F{N}：范围内按全仓函数分排序
        sel[f"F{n}"] = set([k for k in gkey if k[0] in fset][:K_OUT])
        # FF{N}：R4 型——先按文件最高函数分排文件，再逐文件输出
        files_ff = sorted(fset, key=lambda p: (-best_score.get(p, 0.0),
                                               s0_rank_of.get(p, 10 ** 9)))
        ff, seen = [], set()
        for p in files_ff:
            for k in by_file_fn.get(p) or []:
                if k not in seen:
                    seen.add(k)
                    ff.append(k)
                    if len(ff) >= K_OUT:
                        break
            if len(ff) >= K_OUT:
                break
        sel[f"FF{n}"] = set(ff)
        # FR{N}：R5 型——S0 文件序轮转
        sel[f"FR{n}"] = set(_rr_budget(fset_ord, by_file_fn, K_OUT, fset))
    # ---- 005 冻结方法的逐字复现（同一 U_200 池）----
    sf_of = {fn_meta[order[p]]: sf[order[p]] for p in range(len(order))}
    pkeys, pranks, pscores = build_pool(s0_paths, gkey, sf_of)
    for kind in R005:
        sel[kind] = sel_005(kind, pkeys, pranks, pscores)

    # ---- oracle：gold 文件已知（**只作上界，不进入任何在线方法**）----
    # FG{N}：把范围限制到 gold 文件（文件定位完美），再按全仓函数分排序取前 N 个。
    # 这才是「函数层残余」的上界；不做 gold 函数过滤，否则恒为 100% 无信息量。
    sel["FG10"] = set([k for k in gkey if k[0] in gold_files][:10])
    sel["FG20"] = set([k for k in gkey if k[0] in gold_files][:K_OUT])

    # ---- 有序列表（供 NDCG@10 / 召回@10 计算；set 丢顺序）----
    ranked = {}
    ranked["G"] = gkey[:10]
    for n in NBUDGET:
        fset = set(s0_paths[:n])
        ranked[f"F{n}"] = [k for k in gkey if k[0] in fset][:10]
        files_ff = sorted(fset, key=lambda p: (-best_score.get(p, 0.0),
                                               s0_rank_of.get(p, 10 ** 9)))
        ff = []
        for p in files_ff:
            for k in by_file_fn.get(p) or []:
                ff.append(k)
                if len(ff) >= 10:
                    break
            if len(ff) >= 10:
                break
        ranked[f"FF{n}"] = ff
        ranked[f"FR{n}"] = _rr_budget(s0_paths[:n], by_file_fn, 10, fset)
    for kind in R005:
        alli = _pool_at(pranks, K_POOL)
        if kind == "R1p":
            idx = sorted(alli, key=lambda i: (pranks[i][0] or 10 ** 9, i))
        elif kind == "R4p":
            best, order_ = {}, {}
            for i in alli:
                p = pkeys[i][0]
                if p not in best or pscores[i] > best[p]:
                    best[p] = pscores[i]
                    order_[p] = i
            files = sorted(best, key=lambda p: (-best[p], order_[p]))
            by_file_i = {}
            for i in alli:
                by_file_i.setdefault(pkeys[i][0], []).append(i)
            idx = []
            for p in files:
                idx.extend(sorted(by_file_i[p], key=lambda i: (-pscores[i], i)))
        else:                                    # R5p
            file_first = {}
            for i in alli:
                r0 = pranks[i][0] or 10 ** 9
                cur = file_first.get(pkeys[i][0])
                if cur is None or r0 < cur:
                    file_first[pkeys[i][0]] = r0
            files = sorted(file_first, key=lambda p: (file_first[p], p))
            by_file_i = {}
            for i in alli:
                by_file_i.setdefault(pkeys[i][0], []).append(i)
            for p in files:
                by_file_i[p].sort(key=lambda i: (pranks[i][0] or 10 ** 9, i))
            idx, rr = [], 0
            while len(idx) < 10 and rr < K_POOL:
                added = False
                for p in files:
                    lst = by_file_i[p]
                    if rr < len(lst):
                        idx.append(lst[rr])
                        added = True
                        if len(idx) == 10:
                            break
                if not added:
                    break
                rr += 1
        done, out = set(), []
        for i in idx:
            if i not in done:
                done.add(i)
                out.append(pkeys[i])
        ranked[kind] = out[:10]
    ranked["FG10"] = [k for k in gkey if k[0] in gold_files][:10]

    # ---- 逐真实函数落盘 ----
    per_gf = []
    for p, q in gold:
        key = (p, q)
        per_gf.append({
            "p": p, "q": q,
            "file_rank": s0_rank_of.get(p),
            "in_file_rank": in_file_rank.get(key),
            "global_rank": gpos.get(key),
            "in_file_n_funcs": len(by_file_fn.get(p) or []),
            "in_pool100": (gpos.get(key) or 10 ** 9) <= DEPTH_L3,
            "in_pool200": (gpos.get(key) or 10 ** 9) <= DEPTH_POOL,
            "in_methods": sorted(m for m in ALL_M if key in sel[m]),
        })

    fc = {m: gold_set.issubset(sel[m]) for m in ALL_M}
    all_files_in = {str(n): gold_files.issubset(set(s0_paths[:n])) for n in NBUDGET}
    # 函数召回@10、完全覆盖@10、NDCG@10（用户优先级 ①②④ 的口径）
    top10_set = {m: set(ranked.get(m, [])) for m in ALL_M}
    hit10 = {m: len(gold_set & top10_set[m]) for m in ALL_M}
    fc10 = {m: gold_set.issubset(top10_set[m]) for m in ALL_M}
    ndcg10 = {}
    for m in ALL_M:
        lst = ranked.get(m, [])
        dcg = sum(1.0 / math.log2(pos + 2) for pos, k in enumerate(lst)
                  if k in gold_set and pos < 10)
        n_ideal = min(len(gold_set), 10)
        idcg = sum(1.0 / math.log2(pos + 2) for pos in range(n_ideal))
        ndcg10[m] = round(dcg / idcg, 6) if idcg else 0.0

    return {
        "iid": iid, "repo": repo, "n_gold": len(gold), "n_gold_files": len(gold_files),
        "n_py_files": len(paths), "n_functions": len(fn_meta),
        "all_gold_files_in_topN": all_files_in,
        "per_gf": per_gf,
        "fc": fc,
        "hit10": hit10, "fc10": fc10, "ndcg10": ndcg10,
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

    jobs, m0 = [], []
    for iid in sorted(lite_ids):
        rec = labels.get(iid)
        if not rec:
            continue
        src = rows.get(iid)
        if not src:
            continue
        m = rec["m"]["S1"]
        if m < 1:
            m0.append(iid)
            continue
        jobs.append((iid, rec["repo"], src["base_commit"],
                     tokenize_text(src.get("problem_statement") or ""),
                     rec["targets"]["S1"], rec["n_gold_files"]))
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"[main] Lite 300 中 m>=1 的题：{len(jobs)}；m=0 单列：{len(m0)}", flush=True)

    out = os.path.join(args.outdir, "xcheck_l3.jsonl")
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
    json.dump({"n_jobs": len(jobs), "n_m0": len(m0), "m0_ids": m0,
               "errors": dict(errs), "K_OUT": K_OUT, "NBUDGET": list(NBUDGET),
               "methods": ALL_M},
              open(os.path.join(args.outdir, "xcheck_config.json"), "w",
                   encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
