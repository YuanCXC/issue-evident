
"""检验 R_body=89.9% 是不是**空判据**：与随机未读非 gold 函数的基线对比。

若随机非 gold 也有相近的共享稀有词元率，则 R_body 不携带信息（89.9% 是集合大的必然结果）。
本脚本在同一批题上同时算 gold 与随机非 gold 的 R_body。
"""
from __future__ import annotations
import json, random, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    rng = random.Random(20261110)
    g_hit = g_n = n_hit = n_n = 0
    sizes = []
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not read:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        read_funcs = [f for f in P.functions if f["qname"] in read]
        if not read_funcs:
            P.close(); continue
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        read_bodies = Counter()
        for f in read_funcs:
            read_bodies.update(body_of(P, f))
        rare = {t for t in read_bodies if t not in set(terms) and IDENT.match(t) and len(t) >= 4}
        sizes.append(len(rare))

        def has_shared(f):
            return bool(set(body_of(P, f)) & rare)

        for f in P.functions:
            k = (f["path"], f["qname"])
            if k in read_keys:
                continue
            if k in tgt:
                g_n += 1; g_hit += 1 if has_shared(f) else 0
        # 随机非 gold 对照
        nonread = [f for f in P.functions if (f["path"], f["qname"]) not in read_keys
                   and (f["path"], f["qname"]) not in tgt]
        if nonread:
            samp = rng.sample(nonread, min(80, len(nonread)))
            for f in samp:
                n_n += 1; n_hit += 1 if has_shared(f) else 0
        P.close()

    print("rare 词元中位规模:", sorted(sizes)[len(sizes)//2] if sizes else 0)
    print("gold  R_body: %3d / %3d = %5.1f%%" % (g_hit, g_n, 100*g_hit/max(1,g_n)))
    print("非gold R_body: %3d / %3d = %5.1f%%" % (n_hit, n_n, 100*n_hit/max(1,n_n)))
    print("=> 差值 %.1f pp" % (100*g_hit/max(1,g_n) - 100*n_hit/max(1,n_n)))
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1610-rbody-baserate"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"rare_size_median": sorted(sizes)[len(sizes)//2] if sizes else 0,
         "gold": [g_hit, g_n], "nongold": [n_hit, n_n]}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print("->", dest)


main()
