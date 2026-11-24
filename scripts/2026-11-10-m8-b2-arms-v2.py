
"""订正版：「源码新信息」的词项必须按**稀有度**（IDF 高）取，而不是按出现次数取。

上一版用 Counter(body_tok).most_common() 取的是**最频繁**的 body 词元，
那恰好是最泛化的（for / self / value / len），带上它检索等于把 query 稀释到随机。
这是实现口径错误，不是机制结论。

本版四路：
A_issue         issue 词项原样重检索（对照 1）
B_body_rare     已读函数体中 **issue 从未出现** 且 **IDF 最高** 的标识符
C_body_symbol   同上，但只保留**能解析到仓内已有函数名**的（用户要求「符号身份明确」）
AB_union        A 与 B 的并集（检验「新信息是否在 A 之上还有增量」）
D_random        同规模随机（下界）
"""
from __future__ import annotations
import json, math, random, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOPN = 8
ARMS = ("A_issue", "B_body_rare", "C_body_symbol", "AB_union", "D_random")


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    if not rows:
        return []
    return pool.slice_tokens(rows, f["start"], f["end"])


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    out = {k: {"n": 0, "hit": 0, "rows": []} for k in ARMS}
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
        if not fv:
            P.close()
            continue
        missed = tgt - read_keys
        if not missed:
            P.close()
            continue
        n_task += 1
        iss = set(terms)
        bm = pool.BM25([c for (_, c, _) in fv], [n for (_, _, n) in fv])
        names = {k[1] for k in (x[0] for x in fv)}

        body_tok = []
        for f in P.functions:
            if (f["path"], f["qname"]) not in read_keys:
                continue
            body_tok.extend(body_of(P, f))

        def topn(toks, k=TOPN):
            if not toks:
                return []
            sc = bm.score_query(toks)
            order = sorted(range(len(fv)), key=lambda j: (-sc[j], j))
            res = []
            for j in order:
                kk = fv[j][0]
                if kk in read_keys:
                    continue
                res.append(kk)
                if len(res) >= k:
                    break
            return res

        new_tok = [t for t, _ in Counter(body_tok).items()
                   if t not in iss and IDENT.match(t) and len(t) >= 4]
        # 按 IDF 降序取最稀有
        new_tok.sort(key=lambda t: (-bm.idf.get(t, 0.0), t))
        rare = new_tok[:40]
        sym = [t for t in rare if t in names]

        A = topn(list(terms))
        B = topn(rare)
        C = topn(sym)
        AB = topn(list(terms) + rare)
        rng = random.Random(20261110 + len(iid))
        allk = [x[0] for x in fv if x[0] not in read_keys]
        D = rng.sample(allk, min(TOPN, len(allk)))

        for key, cand in (("A_issue", A), ("B_body_rare", B), ("C_body_symbol", C),
                          ("AB_union", AB), ("D_random", D)):
            h = len([k for k in cand if k in missed])
            out[key]["n"] += len(missed)
            out[key]["hit"] += h
            out[key]["rows"].append({"iid": iid, "missed": len(missed), "hit": h})
        P.close()

    print("usable tasks:", n_task)
    print()
    for key in ARMS:
        v = out[key]
        print("%-14s recovery %3d / %3d = %5.1f%%" % (key, v["hit"], v["n"], 100 * v["hit"] / max(1, v["n"])))
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1545-b2-arms-v2"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(json.dumps(
        {"n_tasks": n_task, "topn": TOPN,
         "note": "body 词项按 IDF 降序取（上一版按频次取，口径错）",
         "arms": {k: {"n_missed": v["n"], "n_recovered": v["hit"], "rows": v["rows"]}
                  for k, v in out.items()}}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)


main()
