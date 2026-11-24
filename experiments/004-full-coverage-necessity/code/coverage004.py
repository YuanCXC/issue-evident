"""实验 004：固定预算下的多目标完整覆盖 —— 候选生成与覆盖率计算。

严格按 experiments/004-full-coverage-necessity/README.md 的预注册执行：
  * 四个强基线 B0/B1/B2/B3，全部在 K=20 上比较；
  * 候选池 U = B0@200 ∪ B1@200 ∪ B2@200（仅机械检索，不读标签）；
  * 主指标 FullCoverage@20 = 1[G ⊆ C_20]；
  * 可达性上界 U_full 与 Headroom；
  * m>20 / m=0 单列，不进主分母；m=1 作安全对照。

红线：
  * 只读 data/ 与 runs/early-probes/002 的 labels；真实 m 与真实文件数只作离线分组，不参与候选生成；
  * 不执行仓库代码、不装依赖、不联网、不训练模型。

用法：
  python coverage004.py --outdir runs/early-probes/004/<ts>-<hash> --workers 8
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from multiprocessing import Pool

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"

# ---- 预注册冻结常量 ----
K_MAIN = 20          # 主预算
K_SECOND = 50        # 次指标预算（不参与门槛）
K_POOL = 200         # 候选池预算
K2_FILES = 50        # B2 的文件预算（001 实测最廉价强基线）
TOP10 = 10           # B0 / B3 的文件预算

WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "be",
    "with", "this", "that", "as", "at", "by", "from", "but", "not", "are", "was",
    "were", "when", "which", "would", "should", "could", "can", "will", "if", "then",
    "than", "there", "these", "those", "we", "you", "i", "my", "our", "its", "have",
    "has", "had", "do", "does", "did", "so", "such", "also", "only", "some", "any",
    "all", "no", "self", "none", "true", "false", "return", "def", "class", "import",
    "print", "elif", "else", "while", "try", "except", "finally", "lambda", "yield",
    "pass", "raise", "assert", "global", "nonlocal", "del",
}


def tokenize_text(text: str):
    out = []
    for m in WORD.finditer(text):
        for part in m.group(0).split("_"):
            if not part:
                continue
            for sub in CAMEL.findall(part):
                sub = sub.lower()
                if len(sub) >= 2 and sub not in STOP:
                    out.append(sub)
    return out


def tokenize_lines(content: str):
    rows = []
    for ln, line in enumerate(content.splitlines(), start=1):
        toks = tokenize_text(line)
        if toks:
            rows.append((ln, toks))
    return rows


def slice_tokens(rows, s: int, e: int):
    return [t for ln, toks in rows if s <= ln <= e for t in toks]


class BM25:
    def __init__(self, docs, lengths, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.N = len(docs)
        self.lengths = lengths
        self.avgdl = (sum(lengths) / self.N) if self.N else 1.0
        postings = {}
        for i, c in enumerate(docs):
            for t, tf in c.items():
                postings.setdefault(t, []).append((i, tf))
        self.postings = postings
        self.idf = {t: math.log(1 + (self.N - len(v) + 0.5) / (len(v) + 0.5))
                    for t, v in postings.items()}

    def score_query(self, q_terms):
        scores = [0.0] * self.N
        k1, b, avgdl, L = self.k1, self.b, self.avgdl, self.lengths
        for t in set(q_terms):
            p = self.postings.get(t)
            if not p:
                continue
            idf = self.idf[t]
            for i, tf in p:
                scores[i] += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * L[i] / avgdl))
        return scores


def rrf(rankings, k=60):
    agg = Counter()
    for r in rankings:
        for pos, d in enumerate(r):
            agg[d] += 1.0 / (k + pos + 1)
    return [d for d, _ in agg.most_common()]


# ---------------------------------------------------------------------------
# 预检：重建 S4_from_S1 并与 002 持久化的 m.S4_from_S1 逐题比对
# ---------------------------------------------------------------------------
def reconstruct_s4_from_s1(rec):
    """从 hunks[].assigned_S1 的 (path,qname,start,end) 重建 S4_from_S1。

    规则（与 002 持久值逐题比对校准）：
      1. **不按 (path,qname) 合并区间** —— 同一符号可能因 tie / 多 hunk 出现多个不同区间
         （如 django__django-13410 的 `unlock` 同时有 105-107 与 113-115），
         合并会让它吞掉中间的另一符号，导致漏计。
      2. 对每个 (path,qname,start,end) 条目，若存在**同 path 另一条目**严格包含它，则丢弃。
      3. 最后按 (path,qname) 去重。
    """
    entries = []
    seen = set()
    for h in rec.get("hunks", []):
        for (p, q, s, e) in h.get("assigned_S1") or []:
            t = (p, q, s, e)
            if t in seen:
                continue
            seen.add(t)
            entries.append(t)
    by_path = {}
    for p, q, s, e in entries:
        by_path.setdefault(p, []).append((q, s, e))
    out = set()
    for p, items in by_path.items():
        for q, s, e in items:
            contained = any(
                (s2 <= s and e <= e2 and (e2 - s2) > (e - s))
                for q2, s2, e2 in items if (q2, s2, e2) != (q, s, e)
            )
            if not contained:
                out.add((p, q))
    return out


def preflight_s4(labels_path):
    n_ok = 0
    n_bad = 0
    bad = []
    n_mismatch_any = 0
    for line in open(labels_path, encoding="utf-8"):
        rec = json.loads(line)
        got = len(reconstruct_s4_from_s1(rec))
        want = rec["m"].get("S4_from_S1")
        if want is None:
            continue
        if got == want:
            n_ok += 1
        else:
            n_bad += 1
            if len(bad) < 5:
                bad.append({"iid": rec["iid"], "reconstructed": got, "persisted": want})
        if got != rec["m"]["S1"]:
            n_mismatch_any += 1
    return {"n_match": n_ok, "n_mismatch": n_bad, "examples": bad,
            "n_tasks_where_s4_differs_from_s1": n_mismatch_any}


# ---------------------------------------------------------------------------
# 单题处理
# ---------------------------------------------------------------------------
_CON = None


def _init_worker(db_path):
    global _CON
    _CON = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)


def _rank_coverage(cand_rank, gold, ks):
    """cand_rank: [(path,qname), ...] 已排序；gold: set[(path,qname)]。"""
    out = {}
    for k in ks:
        top = cand_rank[:k]
        hit = sum(1 for x in top if x in gold)
        out[k] = {
            "full": bool(gold) and gold.issubset(set(top)),
            "hits": hit,
            "n_gold": len(gold),
            "recall": (hit / len(gold)) if gold else 0.0,
        }
    return out


def process_one(job):
    iid, repo, base, q_terms, gold_list = job
    gold = {(p, q) for p, q in gold_list}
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

    # --- tokenize file contents once ---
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
        all_toks = [t for _, toks in rows_ln for t in toks]
        paths.append(path)
        line_cache[path] = rows_ln
        file_counters.append(Counter(all_toks))
        file_lengths.append(len(all_toks))
        path_counters.append(Counter(tokenize_text(path)))
    if not paths:
        return {"iid": iid, "error": "no_text"}

    path_to_idx = {p: i for i, p in enumerate(paths)}
    qset = set(q_terms)

    # --- S0 file retriever: 4 views + RRF（与 001 逐条一致）---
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

    prf_terms = list(q_terms)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in file_counters[i].items():
            if t in qset:
                continue
            if t in bm1.idf:
                extra[t] += bm1.idf[t] * c
    prf_terms.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf_terms)
    rank4 = sorted(range(len(paths)), key=lambda i: (-s4[i], i))

    s0_rank = rrf([rank1, rank2, rank3, rank4])
    s0_paths = [paths[i] for i in s0_rank]

    # --- function docs（全仓）---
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
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(Counter(toks))
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    bmf = BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    global_rank = [(fn_meta[i][0], fn_meta[i][1]) for i in order]

    # --- baselines ---
    top10 = set(s0_paths[:TOP10])
    top50 = set(s0_paths[:K2_FILES])
    B0 = [x for x in global_rank if x[0] in top10]
    B1 = global_rank
    B2 = [x for x in global_rank if x[0] in top50]

    # B3：在 S0 前 10 文件间轮转分配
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

    # --- 候选池 U = B0@200 ∪ B1@200 ∪ B2@200 ---
    U = list(dict.fromkeys(B0[:K_POOL] + B1[:K_POOL] + B2[:K_POOL]))
    Uset = set(U)

    ks = [K_MAIN, K_SECOND]
    bases = {"B0": B0, "B1": B1, "B2": B2, "B3": B3}
    res = {
        "iid": iid, "repo": repo, "snapshot_id": sid,
        "n_files": len(paths), "n_functions": len(fn_meta),
        "n_gold": len(gold), "pool_size": len(U),
        "gold_in_pool": len(gold & Uset),
        "reach_class": ("reachable" if gold and gold.issubset(Uset)
                        else "unreachable" if not (gold & Uset)
                        else "partial"),
        "baselines": {},
        "wall_s": round(time.time() - t0, 2),
    }
    for name, rk in bases.items():
        res["baselines"][name] = _rank_coverage(rk, gold, ks)

    # U 自身的完整覆盖（上界；在 U 内部按 B1 全局序截 K 更有意义，但上界问的是「池里有没有」）
    res["U_full_cover"] = bool(gold) and gold.issubset(Uset)
    return res


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--gold-key", default="S1", choices=["S1", "S4_from_S1"],
                    help="真值口径。主口径 S1；S4_from_S1 仅作敏感性分析。")
    ap.add_argument("--outfile", default="per_task.jsonl")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    labels_path = os.path.join(R002, "labels_full2294.jsonl")
    print("[preflight] 重建 S4_from_S1 并与 002 持久值比对 ...", flush=True)
    s4chk = preflight_s4(labels_path)
    print(f"[preflight] match={s4chk['n_match']} mismatch={s4chk['n_mismatch']} "
          f"(S4≠S1 的题: {s4chk['n_tasks_where_s4_differs_from_s1']})", flush=True)
    if s4chk["n_mismatch"]:
        print("[preflight] 示例:", s4chk["examples"], flush=True)
        if args.gold_key == "S4_from_S1":
            raise SystemExit("S4 重建与 002 持久值不一致，敏感性分析作废（预注册 §5）")

    labels = {}
    for line in open(labels_path, encoding="utf-8"):
        d = json.loads(line)
        labels[d["iid"]] = d

    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            rows[d["instance_id"]] = d

    def gold_of(rec):
        if args.gold_key == "S1":
            return [tuple(x) for x in rec["targets"]["S1"]]
        return [tuple(x) for x in reconstruct_s4_from_s1(rec)]

    jobs = []
    for iid, rec in labels.items():
        g = gold_of(rec)
        if not g:
            continue          # m=0 单列，不进分母
        src = rows.get(iid)
        if not src:
            continue
        jobs.append((iid, rec["repo"], src["base_commit"],
                     tokenize_text(src.get("problem_statement") or ""), g))
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"[main] gold={args.gold_key}，待处理 {len(jobs)} 题（已排除 m=0）", flush=True)

    out = os.path.join(args.outdir, args.outfile)
    t0 = time.time()
    n_done = 0
    with Pool(args.workers, initializer=_init_worker, initargs=(DB,)) as pool, \
            open(out, "w", encoding="utf-8") as fo:
        for res in pool.imap_unordered(process_one, jobs, chunksize=4):
            fo.write(json.dumps(res, ensure_ascii=False) + "\n")
            n_done += 1
            if n_done % 100 == 0 or n_done == len(jobs):
                el = time.time() - t0
                print(f"  [{n_done}/{len(jobs)}] el={el/60:.1f}m "
                      f"eta={el/n_done*(len(jobs)-n_done)/60:.1f}m", flush=True)
        fo.flush()
    print(f"[main] done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)

    json.dump({"s4_preflight": s4chk, "n_jobs": len(jobs), "gold_key": args.gold_key,
               "frozen": {"K_MAIN": K_MAIN, "K_SECOND": K_SECOND, "K_POOL": K_POOL,
                          "K2_FILES": K2_FILES, "TOP10": TOP10}},
              open(os.path.join(args.outdir,
                                "frozen_config.json" if args.gold_key == "S1"
                                else "frozen_config_s4.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
