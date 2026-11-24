
"""决定性检验：把源码新信息用作**重排特征**（不是查询词项），能否在窗口内把未读 gold 提前？

上一轮已否证「源码新标识符当 BM25 查询词项」（3.8% vs 15.2%）。
但 §4.13.8 明确写了「作重排特征」这一形态**未测**。本脚本补测。

四路，同一候选域（F15 窗口内、未被读到的函数）、同一读预算（前 4 个）：
  P_bm25      窗口内按 issue-only BM25 排序（基线）
  P_srcbonus  BM25 + alpha × 与已读函数体的稀有词元重合数（连续加成）
  P_callbonus BM25 + 命中「已读函数体中出现的仓内函数名」（调用关系加成）
  P_srconly   纯源码分数（不看 issue）

判据：相对 P_bm25 的恢复率差 + 聚类 bootstrap CI。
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
CAND_F_FILES = 15
TOPK = 4
ALPHA = 1.0
ARMS = ("P_bm25", "P_srcbonus", "P_callbonus", "P_srconly")


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    per_task = []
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
        window = set(P.s0_paths[:CAND_F_FILES])
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        cand = [f for f in P.functions
                if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
        missed = tgt & {(f["path"], f["qname"]) for f in cand}
        if not missed or not read_funcs:
            P.close(); continue

        iss = set(terms)
        cnts, lens, keys = [], [], []
        for f in cand:
            tk = pool.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
            cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
            keys.append((f["path"], f["qname"]))
        bm = pool.BM25(cnts, lens)
        base = bm.score_query(list(terms))

        read_bodies = Counter()
        for f in read_funcs:
            read_bodies.update(body_of(P, f))
        rare = {t for t in read_bodies if t not in iss and IDENT.match(t) and len(t) >= 4}
        names = {k[1] for k in keys} | {f["qname"] for f in read_funcs}

        src, call = [], []
        for f, c in zip(cand, cnts):
            tb = set(body_of(P, f))
            src.append(float(len(tb & rare)))
            call.append(1.0 if (tb & names) - {f["qname"]} else 0.0)

        def order(score):
            idx = sorted(range(len(cand)), key=lambda i: (-score[i], i))
            return [keys[i] for i in idx]

        def zs(v):
            m = sum(v) / len(v)
            sd = (sum((x - m) ** 2 for x in v) / len(v)) ** 0.5 or 1.0
            return [(x - m) / sd for x in v]

        bz, sz, cz = zs(base), zs(src), zs(call)
        ranks = {
            "P_bm25": order(base),
            "P_srcbonus": order([a + ALPHA * s for a, s in zip(bz, sz)]),
            "P_callbonus": order([a + ALPHA * c for a, c in zip(bz, cz)]),
            "P_srconly": order(src),
        }
        row = {"iid": iid, "missed": len(missed),
               "in_window": len(missed)}
        for a in ARMS:
            row[a] = len([k for k in ranks[a][:TOPK] if k in missed])
        per_task.append(row)
        P.close()

    def agg(rows):
        return {a: sum(r[a] for r in rows) for a in ARMS}

    tot = sum(r["missed"] for r in per_task)
    point = agg(per_task)
    print("tasks:", len(per_task), " in-window missed gold:", tot, " TOPK:", TOPK)
    print()
    for a in ARMS:
        print("  %-13s %3d / %3d = %5.1f%%" % (a, point[a], tot, 100 * point[a] / max(1, tot)))
    print()
    rng = random.Random(20261112)
    boots = {a: [] for a in ARMS if a != "P_bm25"}
    for _ in range(1000):
        samp = [per_task[rng.randrange(len(per_task))] for _ in range(len(per_task))]
        s = agg(samp); t = sum(r["missed"] for r in samp) or 1
        for a in boots:
            boots[a].append(100 * (s[a] - s["P_bm25"]) / t)
    print("相对 P_bm25 的百分点差（聚类 bootstrap，1000×）：")
    for a in boots:
        v = sorted(boots[a])
        pt = 100 * (point[a] - point["P_bm25"]) / max(1, tot)
        print("  %-13s Δ=%+5.1fpp  CI [%+.1f, %+.1f]" % (a, pt, v[49], v[949]))
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1640-srcrerank"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(json.dumps(
        {"n_tasks": len(per_task), "n_in_window_missed": tot, "topk": TOPK,
         "alpha": ALPHA, "point": point, "rows": per_task}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print("->", dest)


main()
