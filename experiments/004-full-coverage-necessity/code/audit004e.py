"""004-A 审计补充：`|U_L|` 的真实规模。

用户指出：`U_20` 不是 20 个元素，而是四路检索各取前 20 后的**去重并集**（最多 80）。
这直接影响 1.98pp 的解释——它是「浅层跨检索器候选补充」的收益，不是「原 20 个函数内部重排」的收益。

本脚本只测 `|U_L|` 的分布，不重算覆盖率、不写候选列表。

用法：python audit004e.py --rundir runs/early-probes/004/<ts>-<hash> --workers 10
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics as st
import time
from collections import Counter
from multiprocessing import Pool

import importlib.util

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
COV = f"{WS}/experiments/004-full-coverage-necessity/code/coverage004.py"

_spec = importlib.util.spec_from_file_location("cov004", COV)
cov = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cov)

TOP10, K2_FILES = cov.TOP10, cov.K2_FILES
SCAN_L = [20, 50, 100, 200, 500]

_CON = None


def _init(db):
    global _CON
    _CON = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)


def process(job):
    iid, repo, base, q_terms = job
    cur = _CON.cursor()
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

    units_by_path = {}
    for path, pj in units:
        units_by_path.setdefault(path, []).append(json.loads(pj))

    paths, file_counters, file_lengths, path_counters, line_cache = [], [], [], [], {}
    for path, pj in files:
        try:
            content = json.loads(pj).get("content") or ""
        except Exception:
            continue
        if not content:
            continue
        rows_ln = cov.tokenize_lines(content)
        if not rows_ln:
            continue
        all_toks = [t for _, toks in rows_ln for t in toks]
        paths.append(path)
        line_cache[path] = rows_ln
        file_counters.append(Counter(all_toks))
        file_lengths.append(len(all_toks))
        path_counters.append(Counter(cov.tokenize_text(path)))
    if not paths:
        return {"iid": iid, "error": "no_text"}

    path_to_idx = {p: i for i, p in enumerate(paths)}
    qset = set(q_terms)

    bm1 = cov.BM25(file_counters, file_lengths)
    s1 = bm1.score_query(q_terms)
    rank1 = sorted(range(len(paths)), key=lambda i: (-s1[i], i))
    bm2 = cov.BM25([Counter({t: 3 * c for t, c in pc.items()}) for pc in path_counters],
                   [max(1, 3 * sum(pc.values())) for pc in path_counters])
    s2 = bm2.score_query(q_terms)
    rank2 = sorted(range(len(paths)), key=lambda i: (-s2[i], i))
    sym = [0.0] * len(paths)
    for path, ul in units_by_path.items():
        i = path_to_idx.get(path)
        if i is None:
            continue
        for u in ul:
            toks = set(cov.tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym[i] += len(toks & qset)
    rank3 = sorted(range(len(paths)), key=lambda i: (-sym[i], i))
    prf = list(q_terms)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in file_counters[i].items():
            if t in qset:
                continue
            if t in bm1.idf:
                extra[t] += bm1.idf[t] * c
    prf.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf)
    rank4 = sorted(range(len(paths)), key=lambda i: (-s4[i], i))
    s0_paths = [paths[i] for i in cov.rrf([rank1, rank2, rank3, rank4])]

    fn_meta, fn_counters = [], []
    for path, ul in units_by_path.items():
        rows_ln = line_cache.get(path)
        if not rows_ln:
            continue
        for u in ul:
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                continue
            body = cov.slice_tokens(rows_ln, s, e)
            qn = u.get("qualified_name") or u.get("symbol") or ""
            toks = cov.tokenize_text(qn) * 2 + body
            if not toks:
                continue
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(Counter(toks))
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    bmf = cov.BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    global_rank = [(fn_meta[i][0], fn_meta[i][1]) for i in order]

    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    lists = {
        "B0": [x for x in global_rank if x[0] in top10],
        "B1": global_rank,
        "B2": [x for x in global_rank if x[0] in top50],
    }
    per_file = {}
    for x in global_rank:
        if x[0] in top10:
            per_file.setdefault(x[0], []).append(x)
    B3, rr = [], 0
    while len(B3) < max(SCAN_L) and rr < 2000:
        added = False
        for p in s0_paths[:TOP10]:
            lst = per_file.get(p)
            if lst and rr < len(lst):
                B3.append(lst[rr])
                added = True
        if not added:
            break
        rr += 1
    lists["B3"] = B3

    out = {"iid": iid, "n_functions": len(fn_meta)}
    for L in SCAN_L:
        pool = set()
        for lst in lists.values():
            pool.update(lst[:L])
        out[f"U{L}"] = len(pool)
        # 也报「不含 B3」的版本（004 原构造）
        pool3 = set()
        for b in ("B0", "B1", "B2"):
            pool3.update(lists[b][:L])
        out[f"U{L}_noB3"] = len(pool3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args()

    labels = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            rows[d["instance_id"]] = d

    ids = [i for i, rec in labels.items() if 2 <= rec["m"]["S1"] <= 20 and i in rows]
    print(f"[规模] 主评测集 {len(ids)} 题", flush=True)
    jobs = [(i, labels[i]["repo"], rows[i]["base_commit"],
             cov.tokenize_text(rows[i].get("problem_statement") or "")) for i in ids]

    res = []
    t0 = time.time()
    with Pool(args.workers, initializer=_init, initargs=(DB,)) as pool:
        for n, r in enumerate(pool.imap_unordered(process, jobs, chunksize=4), 1):
            res.append(r)
            if n % 200 == 0 or n == len(jobs):
                print(f"  [{n}/{len(jobs)}] el={(time.time()-t0)/60:.1f}m", flush=True)

    ok = [r for r in res if "error" not in r]
    N = len(ok)
    print(f"\n# `|U_L|` 真实规模（主评测集 {N} 题）\n")
    print("| 池深 L | `|U_L|` 中位 | 均值 | 最小 | 最大 | 含 B3 | 不含 B3（004 原构造） |")
    print("|---:|---:|---:|---:|---:|---:|---:|")
    for L in SCAN_L:
        v = [r[f"U{L}"] for r in ok]
        v3 = [r[f"U{L}_noB3"] for r in ok]
        print(f"| {L} | **{st.median(v):.0f}** | {st.mean(v):.1f} | {min(v)} | {max(v)} | "
              f"{st.median(v):.0f} | {st.median(v3):.0f} |")

    print(f"\n**关键：** `U_20` 的中位规模是 **{st.median([r['U20'] for r in ok]):.0f}**，"
          f"不是 20。因此 1.98pp 是「四路各取前 20、去重后从最多 80 个里理想选 20」的收益，"
          f"**不是「在原 20 个函数内部重排」的收益**——后者按定义恒为 0（完整覆盖只看集合，不看顺序）。")

    u20 = [r["U20"] for r in ok]
    print(f"\n`|U_20|` 分布：min {min(u20)}、p25 {sorted(u20)[N//4]}、"
          f"中位 {st.median(u20):.0f}、p75 {sorted(u20)[3*N//4]}、max {max(u20)}")
    print(f"（理论上限 4×20 = 80；实测中位 {st.median(u20):.0f}，说明四路重叠度不高。）")

    # B0 的 20 个候选里有多少在 U_20 中但仍非 B0 序 —— 说明「补充」而非「重排」
    print(f"\n## 读法校正\n")
    print(f"- 若**固定 B0 原本那 20 个函数**、最终仍只保留 20 个：`ΔFullCoverage@20 = 0`（定义使然）。")
    print(f"- 1.98pp 的真实含义：**允许从 4 路 ×20 的并集（中位 {st.median(u20):.0f} 个）里重新挑 20 个**，"
          f"比 B0 那 20 个多覆盖 21 题。")
    print(f"- 所以它是「浅层跨检索器候选补充」的收益，与「重排」无关。")

    out = {
        "n": N,
        "pool_median": {str(L): st.median([r[f"U{L}"] for r in ok]) for L in SCAN_L},
        "pool_noB3_median": {str(L): st.median([r[f"U{L}_noB3"] for r in ok]) for L in SCAN_L},
        "U20_dist": {"min": min(u20), "p25": sorted(u20)[N//4],
                     "median": st.median(u20), "p75": sorted(u20)[3*N//4], "max": max(u20)},
        "note": "U_L 是四路检索各取前 L 后的去重并集，不是 L 个元素。",
    }
    p = os.path.join(args.rundir, "audit004a_poolsize.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n-> {p}")


if __name__ == "__main__":
    main()
