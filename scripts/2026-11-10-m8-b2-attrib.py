
"""核对：issue-only 重检索命中（12/79）是否就是「同文件」命中（R_file=12/79）。

若两者重合，则「第二批再检索一次」的全部增益 = 文件邻近，与是否读源码无关。
这是判定 B2 增益归因的关键一步。
"""
from __future__ import annotations
import json, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

TOPN = 8

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []

def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    a_hits, f_hits, both, a_only, f_only = set(), set(), 0, 0, 0
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt or not read:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        fv, read_keys = [], set()
        for f in P.functions:
            tk = pool.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
            if not tk:
                continue
            fv.append(((f["path"], f["qname"]), Counter(tk), max(1, len(tk))))
            if f["qname"] in read:
                read_keys.add((f["path"], f["qname"]))
        missed = tgt - read_keys
        if not missed:
            P.close(); continue
        bm = pool.BM25([c for (_, c, _) in fv], [n for (_, _, n) in fv])
        sc = bm.score_query(list(terms))
        order = sorted(range(len(fv)), key=lambda j: (-sc[j], j))
        cand = []
        for j in order:
            kk = fv[j][0]
            if kk in read_keys:
                continue
            cand.append(kk)
            if len(cand) >= TOPN:
                break
        read_files = {f["path"] for f in P.functions if f["qname"] in read}
        for k in cand:
            if k in missed:
                a_hits.add((iid, k))
                if k[0] in read_files:
                    both += 1
                else:
                    a_only += 1
        for k in missed:
            if k[0] in read_files:
                f_hits.add((iid, k))
                if (iid, k) not in a_hits:
                    f_only += 1
        P.close()
    print("issue-only top8 命中 missed gold :", len(a_hits))
    print("同文件可达的 missed gold        :", len(f_hits))
    print("交集（既同文件又被抓到）        :", both)
    print("仅 issue 抓到（不同文件）        :", a_only)
    print("仅同文件可达但未抓到            :", f_only)

main()
