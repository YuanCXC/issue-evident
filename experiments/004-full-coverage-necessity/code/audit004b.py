"""004-A 审计（第二步）：落盘逐目标的四基线名次，据此离线计算 OracleFC@20(U_L)。

为什么必须重跑：`per_task.jsonl` 只存了「该组是否完整覆盖」的布尔，没存候选列表与逐目标名次，
因此 `OracleFC@20(U_L)`（池深 L、预算固定 20、允许理想选择器）无法从现有产物算出。

只落盘**极小**的中间量（每题的逐目标名次），不落候选列表：
  for 每个 gold 函数 g：b0_rank / b1_rank / b2_rank / b3_rank（不在该组序里则为 null）

据此可离线算任意 L 的：
  g ∈ U_L  iff  任一基线 rank(g) <= L
  OracleFC@20(U_L) = 1[ G ⊆ U_L 且 |G| <= 20 ]

顺带修正 004 的一个真实缺陷：`U = B0@200 ∪ B1@200 ∪ B2@200` **不含 B3**，
而 B3 的排名来自「top10 文件内轮转」，可越过 B0@200 的截断（首个反例：
`sphinx-doc__sphinx-8719`，B3 完整覆盖但 G ⊄ U）。故 U_L 默认纳入 B3@L，并同时报不纳入的版本。

用法：python audit004b.py --rundir runs/early-probes/004/<ts>-<hash> --workers 10
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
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

K_MAIN = cov.K_MAIN      # 20
TOP10 = cov.TOP10        # 10
K2_FILES = cov.K2_FILES  # 50
SCAN_L = [20, 50, 100, 200, 500]


def _init(db):
    global _CON
    _CON = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)


_CON = None


def process(job):
    iid, repo, base, q_terms, gold_list = job
    gold = {(p, q) for p, q in gold_list}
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

    # ---- 文件级：与 001/004 逐条一致的四视图 + RRF ----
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
    sym_score = [0.0] * len(paths)
    for path, u_list in units_by_path.items():
        i = path_to_idx.get(path)
        if i is None:
            continue
        for u in u_list:
            toks = set(cov.tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym_score[i] += len(toks & qset)
    rank3 = sorted(range(len(paths)), key=lambda i: (-sym_score[i], i))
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

    # ---- 函数级：全局序（= B1 序）----
    fn_meta, fn_counters = [], []
    for path, u_list in units_by_path.items():
        rows_ln = line_cache.get(path)
        if not rows_ln:
            continue
        for u in u_list:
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

    # ---- 四组序 ----
    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    lists = {}
    lists["B0"] = [x for x in global_rank if x[0] in top10]
    lists["B1"] = global_rank
    lists["B2"] = [x for x in global_rank if x[0] in top50]
    per_file = {}
    for x in global_rank:
        if x[0] in top10:
            per_file.setdefault(x[0], []).append(x)
    B3 = []
    rr = 0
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

    # ---- 逐 gold 名次 ----
    ranks = {b: {} for b in lists}
    for b, lst in lists.items():
        for pos, key in enumerate(lst, start=1):
            if key in gold and key not in ranks[b]:
                ranks[b][key] = pos
    gold_out = []
    for (p, q) in sorted(gold):
        gold_out.append({
            "path": p, "qname": q,
            "B0": ranks["B0"].get((p, q)),
            "B1": ranks["B1"].get((p, q)),
            "B2": ranks["B2"].get((p, q)),
            "B3": ranks["B3"].get((p, q)),
        })
    return {"iid": iid, "repo": repo, "n_gold": len(gold),
            "n_functions": len(fn_meta), "n_files": len(paths),
            "s0_has_gold_file": sorted({p for p, q in gold})[0] in set(s0_paths),
            "gold_ranks": gold_out}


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

    main_ids = [i for i, rec in labels.items()
                if 2 <= rec["m"]["S1"] <= K_MAIN and i in rows]
    print(f"[审计] 主评测集 {len(main_ids)} 题", flush=True)
    jobs = [(i, labels[i]["repo"], rows[i]["base_commit"],
             cov.tokenize_text(rows[i].get("problem_statement") or ""),
             [tuple(x) for x in labels[i]["targets"]["S1"]]) for i in main_ids]

    out_rows = []
    t0 = time.time()
    with Pool(args.workers, initializer=_init, initargs=(DB,)) as pool:
        for n, res in enumerate(pool.imap_unordered(process, jobs, chunksize=4), 1):
            out_rows.append(res)
            if n % 200 == 0 or n == len(jobs):
                el = time.time() - t0
                print(f"  [{n}/{len(jobs)}] el={el/60:.1f}m eta={el/n*(len(jobs)-n)/60:.1f}m",
                      flush=True)

    ok = [r for r in out_rows if "error" not in r]
    print(f"[审计] 成功 {len(ok)}，异常 {len(out_rows)-len(ok)}")

    p = os.path.join(args.rundir, "audit004a_gold_ranks.jsonl")
    with open(p, "w", encoding="utf-8") as f:
        for r in ok:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"-> {p}")


if __name__ == "__main__":
    main()
