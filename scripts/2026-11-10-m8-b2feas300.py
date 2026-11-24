
"""Lite 300 全量的 B2 可行性（零调用）：确定 B1 vs B2 实验的真实样本量。

100 题上池内 missed gold 只有 60 个（49 题），配对 McNemar 在 n=60 时
0.15 -> 0.40 的功效仅 0.58，不够。本脚本测 300 题的真实规模。
"""
from __future__ import annotations
import json, sys, time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

CAND_F_FILES = 15

def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []

def main():
    ids = sorted(pool.lite_ids())
    gold = E.load_gold(pool.lite_ids())
    print("lite ids:", len(ids), " gold entries:", len(gold), flush=True)
    rows = []
    t0 = time.time()
    for i, iid in enumerate(ids, 1):
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception as exc:
            rows.append({"iid": iid, "error": str(exc)[:80]}); continue
        window = set(P.s0_paths[:CAND_F_FILES])
        # 用真实 A2 首轮读集合不可得（未跑过），故用「BM25 前 6」近似首读集
        cnts, lens = [], []
        for f in P.functions:
            tk = pool.tokenize_text(f["qname"] or "")*2 + body_of(P, f)
            cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
        bm = pool.BM25(cnts, lens)
        sc = bm.score_query(list(terms))
        order = sorted(range(len(P.functions)), key=lambda i: (-sc[i], i))
        first_read = {(P.functions[i]["path"], P.functions[i]["qname"]) for i in order[:6]}
        read_files = {k[0] for k in first_read}
        cand = [f for f in P.functions if f["path"] in window
                and (f["path"], f["qname"]) not in first_read]
        missed_window = tgt & {(f["path"], f["qname"]) for f in cand}
        missed_all = tgt - first_read
        if not missed_all:
            P.close(); continue
        cand_keys = {(c["path"], c["qname"]) for c in cand}
        ranked = [P.functions[i] for i in order
                  if (P.functions[i]["path"], P.functions[i]["qname"]) in cand_keys]
        byf = defaultdict(list)
        for f in ranked: byf[f["path"]].append(f)
        f10 = []
        for p, fs in byf.items():
            f10.extend((x["path"], x["qname"]) for x in fs[:10])
        b30 = [(x["path"], x["qname"]) for x in ranked[:30]]
        rows.append({"iid": iid, "n_missed_all": len(missed_all),
                     "n_missed_window": len(missed_window),
                     "missed": sorted(missed_window),
                     "in_b30": len([k for k in b30 if k in missed_window]),
                     "in_f10": len([k for k in f10 if k in missed_window]),
                     "b30_hit4": len([k for k in b30[:4] if k in missed_window])})
        P.close()
        if i % 25 == 0:
            print("  %d/%d  %.0fs" % (i, len(ids), time.time()-t0), flush=True)

    tot_win = sum(r["n_missed_window"] for r in rows)
    tot_all = sum(r["n_missed_all"] for r in rows)
    n_task_miss = sum(1 for r in rows if r["n_missed_window"] > 0)
    print()
    print("tasks with function gold:", len(rows))
    print("  tasks with in-window missed gold:", n_task_miss)
    print("  in-window missed gold total:", tot_win)
    print("  all missed gold total       :", tot_all)
    print("  B_30 membership :", sum(r["in_b30"] for r in rows), "= %.1f%%" % (100*sum(r["in_b30"] for r in rows)/max(1,tot_win)))
    print("  F_10x15 membership:", sum(r["in_f10"] for r in rows), "= %.1f%%" % (100*sum(r["in_f10"] for r in rows)/max(1,tot_win)))
    print("  B0' (BM25 top4) :", sum(r["b30_hit4"] for r in rows), "= %.1f%%" % (100*sum(r["b30_hit4"] for r in rows)/max(1,tot_win)))
    dest = ROOT/"runs/early-probes/009-mechanism-library/20261110T1730-b2feas300"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"n_tasks_gold": len(rows), "n_tasks_with_window_miss": n_task_miss,
         "n_missed_window": tot_win, "n_missed_all": tot_all,
         "b30_members": sum(r["in_b30"] for r in rows),
         "f10_members": sum(r["in_f10"] for r in rows),
         "b0_hit4": sum(r["b30_hit4"] for r in rows)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)

main()
