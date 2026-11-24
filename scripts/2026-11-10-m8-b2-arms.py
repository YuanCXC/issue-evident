
"""零调用对照：B2 的三种「第二批候选」生成方式，在**同一批题、同一 read 集合**上比较。

A  issue-only   : 用 issue 词项原样再做一次全仓函数 BM25（用户点名要的对照）
B  body-all     : 已读函数体里**issue 从未出现**的标识符（宽口径，上一步已测 2/79）
C  body-symbol  : 只取**能解析到仓内既有函数名**的标识符（用户要求的「符号身份明确」）
D  random       : 同规模随机（下界）

判据：D 之上的差值即为该路信息的独立贡献。
"""
from __future__ import annotations
import json, random, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E
import m8_state as S

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOPN = 8

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    if not rows: return []
    return pool.slice_tokens(rows, f["start"], f["end"])

def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    out = {k: {"n": 0, "hit": 0, "rows": []} for k in ("A_issue", "B_body_all", "C_body_symbol", "D_random")}
    n_task = 0
    callee_probe = []
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt or not read: continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        fv, read_keys = [], set()
        for f in P.functions:
            tk = pool.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
            if not tk: continue
            fv.append(((f["path"], f["qname"]), Counter(tk), max(1, len(tk))))
            if f["qname"] in read: read_keys.add((f["path"], f["qname"]))
        if not fv: continue
        missed = tgt - read_keys
        if not missed: P.close(); continue
        n_task += 1
        iss = set(terms)
        bm = pool.BM25([c for (_, c, _) in fv], [n for (_, _, n) in fv])
        names = {k[1] for k in (x[0] for x in fv)}

        # 已读函数体
        body_tok = []
        callees = Counter()
        for f in P.functions:
            if (f["path"], f["qname"]) not in read_keys: continue
            tk = body_of(P, f)
            body_tok.extend(tk)
            for t in set(tk):
                if t in names and t not in (f["qname"] or ""):
                    callees[t] += 1

        def topn(toks, k=TOPN):
            sc = bm.score_query(toks)
            order = sorted(range(len(fv)), key=lambda j: (-sc[j], j))
            res = []
            for j in order:
                kk = fv[j][0]
                if kk in read_keys: continue
                res.append(kk)
                if len(res) >= k: break
            return res

        A = topn(list(terms))
        body_clue = [t for t, _ in Counter(body_tok).most_common() if t not in iss and IDENT.match(t) and len(t) >= 4]
        B = topn(body_clue[:40])
        C = topn([t for t, _ in callees.most_common(20)])
        rng = random.Random(hash(iid) & 0xffff)
        allk = [x[0] for x in fv if x[0] not in read_keys]
        D = rng.sample(allk, min(TOPN, len(allk)))

        for key, cand in (("A_issue", A), ("B_body_all", B), ("C_body_symbol", C), ("D_random", D)):
            h = len([k for k in cand if k in missed])
            out[key]["n"] += len(missed)
            out[key]["hit"] += h
            out[key]["rows"].append({"iid": iid, "missed": len(missed), "hit": h})
        callee_probe.append({"iid": iid, "n_callees": len(callees),
                             "C_hit": len([k for k in C if k in missed]),
                             "C_size": len(C)})
        P.close()

    print("usable tasks:", n_task)
    print()
    for key in ("A_issue", "B_body_all", "C_body_symbol", "D_random"):
        v = out[key]
        print("%-14s recovery %3d / %3d = %5.1f%%" % (key, v["hit"], v["n"], 100*v["hit"]/max(1,v["n"])))
    print()
    print("C 路每题的 callee 数量：median",
          sorted(x["n_callees"] for x in callee_probe)[len(callee_probe)//2])
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1530-b2-arms"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(json.dumps(
        {"n_tasks": n_task, "topn": TOPN,
         "arms": {k: {"n_missed": v["n"], "n_recovered": v["hit"], "rows": v["rows"]}
                  for k, v in out.items()},
         "callee_probe": callee_probe}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)

main()
