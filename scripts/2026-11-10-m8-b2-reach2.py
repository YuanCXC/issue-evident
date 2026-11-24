
"""复核 R_name 是否被我低估：改用**裸符号名**（去掉类前缀）匹配调用点。

qname 形如 "Model._cstack"，而调用点里写的是 "_cstack" 或 "self._cstack"。若只按全名匹配会漏。
同时测 R_name_bare（裸名出现在已读函数体）与「裸名 + 同文件」联合上界。
"""
from __future__ import annotations
import json, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []

def bare(qn):
    return qn.rsplit(".", 1)[-1]

def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    tot = 0
    c = Counter()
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
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        read_files = {f["path"] for f in read_funcs}
        body_set = Counter()
        for f in read_funcs:
            body_set.update(body_of(P, f))
        for (path, qn) in sorted(tgt - read_keys):
            tot += 1
            b = bare(qn)
            in_body = qn in body_set or b in body_set
            if in_body:
                c["R_name_bare"] += 1
            if path in read_files:
                c["R_file"] += 1
            if in_body or path in read_files:
                c["ANY_strong"] += 1
        P.close()
    print("missed gold:", tot)
    for k in ("R_file", "R_name_bare", "ANY_strong"):
        print("  %-12s %3d / %3d = %5.1f%%" % (k, c[k], tot, 100*c[k]/max(1,tot)))

main()
