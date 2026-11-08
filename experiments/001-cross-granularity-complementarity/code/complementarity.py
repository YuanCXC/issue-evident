"""实验 001：跨粒度互补性必要性实验。

问题：全仓函数级检索能否在固定检查预算内，找到 S0 文件级检索遗漏的金标准函数？

四组对照（用户方案，定义见 experiments/001-cross-granularity-complementarity/README.md）：
  A = S0 文件前 10 名内的函数（函数按同一全局打分器排序，再按文件过滤）
  B = 全仓函数直接检索
  C = S0 文件前 100 名内的函数（同 A 的过滤方式）
  D = A ∪ B 等预算并集（仅诊断上界，不是新算法）

约束：只读 data/，不执行仓库代码、不装依赖、不联网；
      金标准补丁仅作评测标签，绝不作为方法输入。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime, timezone

DB = "E:/Code_Personal/Subject/evident/data/原始数据/repository_runtime_benchmark.sqlite3"
LITE = "E:/Code_Personal/Subject/evident/data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = "E:/Code_Personal/Subject/evident/data/原始数据/SWE-bench/jsonl/test.jsonl"
WS = "E:/Code_Personal/Subject/evident"

WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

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


def tokenize_text(text: str) -> list[str]:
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
        self.idf = {
            t: math.log(1 + (self.N - len(v) + 0.5) / (len(v) + 0.5))
            for t, v in postings.items()
        }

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


def parse_patch_old_ranges(patch: str):
    out, cur = {}, None
    for line in patch.splitlines():
        if line.startswith("--- a/"):
            cur = line[6:].strip()
            out.setdefault(cur, [])
        elif line.startswith("@@") and cur is not None:
            m = HUNK.match(line)
            if not m:
                continue
            s = int(m.group(1))
            n = int(m.group(2)) if m.group(2) else 1
            if n == 0:
                s, n = max(1, s), 1
            out[cur].append((s, s + n - 1))
    return {p: v for p, v in out.items() if v}


def gold_function_keys(cur, sid, ranges):
    """Innermost gold function/method units overlapping pre-fix hunks. Label only."""
    picked = {}
    for path, spans in ranges.items():
        if not path.endswith(".py"):
            continue
        r = cur.execute(
            "SELECT file_version_id FROM snapshot_file_memberships WHERE snapshot_id=? AND path=?",
            (sid, path),
        ).fetchone()
        if not r:
            continue
        fvid = r[0]
        units = cur.execute(
            "SELECT evidence_id, unit_type, payload_json FROM evidence_units "
            "WHERE file_version_id=? AND unit_type IN ('function','method','class')",
            (fvid,),
        ).fetchall()
        parsed = []
        for eid, ut, pj in units:
            u = json.loads(pj)
            s, e = u.get("start_line"), u.get("end_line")
            if s and e:
                parsed.append((eid, ut, s, e, u.get("qualified_name") or u.get("symbol") or ""))
        for (hs, he) in spans:
            hits = [p for p in parsed if not (p[3] < hs or p[2] > he)]
            if not hits:
                continue
            fn = [p for p in hits if p[1] in ("function", "method")]
            pool = fn if fn else hits
            best = min(p[3] - p[2] for p in pool)
            for p in pool:
                if p[3] - p[2] == best:
                    picked[p[0]] = (p[1], p[4], path)
    keys = set()
    for eid, v in picked.items():
        if v[0] in ("function", "method"):
            keys.add((v[2], v[1]))
    return keys


def run_one(cur, task, row, kfs):
    iid = task["instance_id"]
    repo, base = task["repo"], task["base_commit"]
    r = cur.execute(
        "SELECT snapshot_id FROM snapshots WHERE repo=? AND base_commit=?", (repo, base)
    ).fetchone()
    if not r:
        return {"iid": iid, "error": "no_snapshot"}
    sid = r[0]

    q_terms = tokenize_text(row.get("problem_statement") or "")
    if not q_terms:
        return {"iid": iid, "error": "empty_query"}
    qset = set(q_terms)

    t0 = time.time()
    # files + content in one pass
    files = cur.execute(
        "SELECT m.path, m.file_version_id, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'",
        (sid,),
    ).fetchall()
    # all function/method units for the snapshot in one pass
    units = cur.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e ON e.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')",
        (sid,),
    ).fetchall()
    t_fetch = time.time() - t0
    if not files:
        return {"iid": iid, "error": "no_py_files"}

    units_by_path = {}
    for path, pj in units:
        units_by_path.setdefault(path, []).append(json.loads(pj))

    t0 = time.time()
    paths, file_counters, file_lengths, path_counters = [], [], [], []
    line_cache = {}     # path -> tokenize_lines result
    for path, fvid, pj in files:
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
    t_tok = time.time() - t0
    if not paths:
        return {"iid": iid, "error": "no_text"}

    path_to_idx = {p: i for i, p in enumerate(paths)}

    # ---------- S0 file retriever: 4 views + RRF ----------
    t0 = time.time()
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
            toks = set(tokenize_text((u.get("qualified_name") or u.get("symbol") or "")))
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
    s0_pos = {p: k for k, p in enumerate(s0_paths)}
    t_file = time.time() - t0

    # ---------- function-level BM25 over whole repo ----------
    t0 = time.time()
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
            toks = tokenize_text(qn) * 2 + body     # name boost
            if not toks:
                continue
            fn_meta.append((path, qn, len(toks)))
            fn_counters.append(Counter(toks))
    t_fn_doc = time.time() - t0
    if not fn_counters:
        return {"iid": iid, "error": "no_functions"}

    t0 = time.time()
    bmf = BM25(fn_counters, [m[2] for m in fn_meta])
    sf = bmf.score_query(q_terms)
    order = sorted(range(len(fn_meta)), key=lambda i: (-sf[i], fn_meta[i][0], fn_meta[i][1]))
    b_rank = [(fn_meta[i][0], fn_meta[i][1]) for i in order]
    t_fn_score = time.time() - t0

    # ---------- labels ----------
    ranges = parse_patch_old_ranges(row.get("patch") or "")
    gold_keys = gold_function_keys(cur, sid, ranges)
    gold_files = sorted(p for p in ranges if p.endswith(".py"))
    gf = gold_files[0] if gold_files else None

    top10 = set(s0_paths[:10])
    top100 = set(s0_paths[:100])
    A_rank = [x for x in b_rank if x[0] in top10]
    C_rank = [x for x in b_rank if x[0] in top100]

    def first_hit(rank_list, ks):
        out = {}
        for k in ks:
            hit = None
            for pos, key in enumerate(rank_list[:k]):
                if key in gold_keys:
                    hit = pos + 1
                    break
            out[str(k)] = hit
        return out

    K = kfs[0]
    D_top = list(dict.fromkeys(A_rank[:K] + b_rank[:K]))
    res = {
        "iid": iid, "repo": repo, "snapshot_id": sid,
        "n_files": len(paths), "n_functions": len(fn_meta),
        "n_issue_terms": len(q_terms),
        "gold_files": gold_files,
        "gold_fn_count": len(gold_keys),
        "gold_file_s0_rank": (s0_pos.get(gf) + 1) if gf in s0_pos else None,
        "gold_file_in_top10": bool(gf and gf in top10),
        "gold_file_in_top100": bool(gf and gf in top100),
        "A_first_hit": first_hit(A_rank, kfs),
        "B_first_hit": first_hit(b_rank, kfs),
        "C_first_hit": first_hit(C_rank, kfs),
        "D_union_hit20": any(x in gold_keys for x in D_top),
        "n_fn_in_top10": len(A_rank),
        "n_fn_in_top100": len(C_rank),
        "B_top20_parent_files": sorted({p for p, _ in b_rank[:20]}),
        "timing": {
            "fetch": round(t_fetch, 1), "tok": round(t_tok, 1),
            "file_idx": round(t_file, 1), "fn_doc": round(t_fn_doc, 1),
            "fn_score": round(t_fn_score, 1),
        },
    }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--tag", default="")
    args = ap.parse_args()

    lite = json.load(open(LITE, encoding="utf-8"))
    tasks = lite["tasks"]
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["instance_id"]:
                rows[d["instance_id"]] = d
    tasks = [t for t in tasks if t["instance_id"] in rows]
    if args.limit:
        tasks = tasks[: args.limit]

    stamp = datetime.now(timezone.utc).astimezone().strftime("%Y%m%dT%H%M%S")
    short = hashlib.sha256(f"{len(tasks)}|{args.tag}".encode()).hexdigest()[:8]
    outdir = args.out or os.path.join(WS, "runs", "001", f"{stamp}-{short}")
    os.makedirs(outdir, exist_ok=True)
    jl = os.path.join(outdir, "results.jsonl")
    print(f"outdir={outdir}\nn={len(tasks)}", flush=True)

    kfs = [10, 20, 50, 100]
    con = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
    cur = con.cursor()

    t_start = time.time()
    with open(jl, "w", encoding="utf-8") as fo:
        for i, t in enumerate(tasks):
            t0 = time.time()
            try:
                res = run_one(cur, t, rows[t["instance_id"]], kfs)
            except Exception as e:
                res = {"iid": t["instance_id"], "error": f"{type(e).__name__}: {e}"}
            res["wall_s"] = round(time.time() - t0, 1)
            fo.write(json.dumps(res, ensure_ascii=False) + "\n")
            fo.flush()
            if i % 10 == 0 or i == len(tasks) - 1:
                el = time.time() - t_start
                eta = el / (i + 1) * (len(tasks) - i - 1)
                print(f"[{i+1}/{len(tasks)}] {res['iid']:34s} {res.get('wall_s')}s "
                      f"el={el/60:.1f}m eta={eta/60:.1f}m {res.get('error','')}", flush=True)
    con.close()
    print(f"\nDONE {(time.time()-t_start)/60:.1f} min -> {jl}", flush=True)


if __name__ == "__main__":
    main()
