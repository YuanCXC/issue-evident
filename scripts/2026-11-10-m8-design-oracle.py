
"""B1/B2 受控设计的三个先决数（零调用）：

1) 短名单规模：B1/B2 都要在「模型能看到的候选列表」里选，不能是 1147 个。
   给定短名单 M，oracle（短名单内选最优 4 个）能恢复多少？
2) 可测效应量：n=60 个池内 missed gold 下，B1 vs B2 的 McNemar 功效是多少？
3) 扩题到 Lite 300 后，池内 missed gold 有多少？
"""
from __future__ import annotations
import json, random, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

CAND_F_FILES = 15
K = 4
MS = (10, 20, 30, 50)

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []

def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    rows = []
    for rec in recs:
        iid = rec["iid"]; read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p,q) for (p,q) in g.get("targets", [])}
        if not tgt or not read: continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception: continue
        window = set(P.s0_paths[:CAND_F_FILES])
        read_keys = {(f["path"], f["qname"]) for f in P.functions if f["qname"] in read}
        cand = [f for f in P.functions if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
        missed = tgt & {(f["path"], f["qname"]) for f in cand}
        if not missed: P.close(); continue
        cnts, lens = [], []
        for f in cand:
            tk = pool.tokenize_text(f["qname"] or "")*2 + body_of(P, f)
            cnts.append(Counter(tk)); lens.append(max(1,len(tk)))
        bm = pool.BM25(cnts, lens)
        sc = bm.score_query(list(terms))
        order = sorted(range(len(cand)), key=lambda i: (-sc[i], i))
        keys = [(cand[i]["path"], cand[i]["qname"]) for i in order]
        rows.append({"iid": iid, "missed": missed, "keys": keys})
        P.close()

    tot = sum(len(r["missed"]) for r in rows)
    print("tasks:", len(rows), " in-window missed gold:", tot)
    print()
    print("短名单 M 与 oracle 恢复（短名单内取最优 K=%d）：" % K)
    print("  %-4s %-28s %-22s" % ("M", "BM25 前 K 命中", "短名单内 oracle 上界"))
    for M in MS:
        bm_hit = 0; orc = 0
        for r in rows:
            short = r["keys"][:M]
            bm_hit += len([k for k in short[:K] if k in r["missed"]])
            orc += min(K, len([k for k in short if k in r["missed"]]))
        print("  %-4d %3d/%d = %5.1f%%%s %3d/%d = %5.1f%%"
              % (M, bm_hit, tot, 100*bm_hit/tot, " "*10, orc, tot, 100*orc/tot))
    print()
    print("读预算 K 单独变化（全池，不限短名单）的 oracle：每池 min(K,n_missed)")
    for k in (4, 6, 8, 12):
        o = sum(min(k, len(r["missed"])) for r in rows)
        print("  K=%-3d oracle %3d/%d = %5.1f%%" % (k, o, tot, 100*o/tot))
    dest = ROOT/"runs/early-probes/009-mechanism-library/20261110T1705-design"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"n_tasks": len(rows), "n_missed": tot, "k": K, "shortlists": list(MS)},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)

main()
