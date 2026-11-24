
"""k 曲线：body-clue 路的劣势是「排序」还是「信息」？

若 body-clue 在小 k 落后、大 k 追上，则是排序问题（可改判据）；
若大 k 仍显著落后，则是信息问题（该路本身没有 gold 可达性）。
"""
from __future__ import annotations
import json, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
KS = (8, 20, 40, 80, 200)

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []

def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    arms = ("A_issue", "B_body_rare", "C_body_symbol")
    acc = {a: {k: 0 for k in KS} for a in arms}
    tot = 0
    n_task = 0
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
        if not missed or not fv:
            P.close(); continue
        n_task += 1
        tot += len(missed)
        iss = set(terms)
        bm = pool.BM25([c for (_, c, _) in fv], [n for (_, _, n) in fv])
        names = {k[1] for k in (x[0] for x in fv)}
        body_tok = Counter()
        for f in P.functions:
            if (f["path"], f["qname"]) in read_keys:
                body_tok.update(body_of(P, f))
        new_tok = [t for t in body_tok if t not in iss and IDENT.match(t) and len(t) >= 4]
        new_tok.sort(key=lambda t: (-bm.idf.get(t, 0.0), t))
        rare = new_tok[:40]
        sym = [t for t in rare if t in names]

        for name, toks in (("A_issue", list(terms)), ("B_body_rare", rare), ("C_body_symbol", sym)):
            if not toks:
                continue
            sc = bm.score_query(toks)
            order = sorted(range(len(fv)), key=lambda j: (-sc[j], j))
            seq = []
            for j in order:
                kk = fv[j][0]
                if kk in read_keys:
                    continue
                seq.append(kk)
            for k in KS:
                acc[name][k] += len([c for c in seq[:k] if c in missed])
        P.close()

    print("tasks:", n_task, " missed gold:", tot)
    print()
    print("%-14s" % "arm", "".join("%8s" % ("k=%d" % k) for k in KS))
    for a in arms:
        print("%-14s" % a, "".join("%7.1f%%" % (100*acc[a][k]/max(1,tot)) for k in KS))
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1615-kcurve"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"n_tasks": n_task, "n_missed": tot, "ks": list(KS),
         "recovered": {a: acc[a] for a in arms}}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)

main()
