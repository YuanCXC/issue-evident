
"""承重检验：300 题那行用的「BM25 前 6 作首轮读集合」代理，误差有多大？

上一节 §4.14.5 里我用了代理并写了口径警告，但没量化。这个误差直接决定
「76.7% 天花板」这个数是真数还是代理产物——而天花板决定三臂实验值不值得做。

做法：在同一批 100 题上，分别用**真实 A2 读集合**与**BM25 前 6 代理**算：
  missed gold 总数 / 其中落在 F15 窗口内的数 / F_10x15 成员覆盖 / B0' 恢复率
两者之差 = 代理误差。
"""
from __future__ import annotations
import json, sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

CAND_F_FILES = 15
K = 4
PROXY_N = 6


def body_of(P, f):
    rows = P.line_cache.get(f["path"])
    return pool.slice_tokens(rows, f["start"], f["end"]) if rows else []


def measure(P, terms, tgt, read_keys, bm_scored):
    window = set(P.s0_paths[:CAND_F_FILES])
    cand = [f for f in P.functions
            if f["path"] in window and (f["path"], f["qname"]) not in read_keys]
    cand_keys = {(f["path"], f["qname"]) for f in cand}
    missed_window = tgt & cand_keys
    missed_all = tgt - read_keys
    ranked = [f for f in bm_scored if (f["path"], f["qname"]) in cand_keys]
    byf = defaultdict(list)
    for f in ranked:
        byf[f["path"]].append(f)
    f10 = []
    for p, fs in byf.items():
        f10.extend((x["path"], x["qname"]) for x in fs[:10])
    b0 = [(x["path"], x["qname"]) for x in ranked[:K]]
    return {
        "n_missed_all": len(missed_all),
        "n_missed_window": len(missed_window),
        "in_f10": len([k for k in f10 if k in missed_window]),
        "b0_hit": len([k for k in b0 if k in missed_window]),
        "f10_size": len(f10),
    }


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    agg = {"real": Counter(), "proxy": Counter()}
    tasks = 0
    overlap_read = []
    for rec in recs:
        iid = rec["iid"]
        read_q = list(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        cnts, lens = [], []
        for f in P.functions:
            tk = pool.tokenize_text(f["qname"] or "") * 2 + body_of(P, f)
            cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
        bm = pool.BM25(cnts, lens)
        sc = bm.score_query(list(terms))
        order = sorted(range(len(P.functions)), key=lambda i: (-sc[i], i))
        bm_scored = [P.functions[i] for i in order]

        read_real = {(f["path"], f["qname"]) for f in P.functions if f["qname"] in set(read_q)}
        read_proxy = {(bm_scored[i]["path"], bm_scored[i]["qname"]) for i in range(min(PROXY_N, len(bm_scored)))}
        overlap_read.append(len(read_real & read_proxy) / max(1, len(read_real)))

        r = measure(P, terms, tgt, read_real, bm_scored)
        p = measure(P, terms, tgt, read_proxy, bm_scored)
        if r["n_missed_all"] == 0 and p["n_missed_all"] == 0:
            P.close(); continue
        tasks += 1
        for k in ("n_missed_all", "n_missed_window", "in_f10", "b0_hit", "f10_size"):
            agg["real"][k] += r[k]
            agg["proxy"][k] += p[k]
        P.close()

    print("tasks compared:", tasks)
    ov = sorted(overlap_read)
    print("首读集合重合度（real vs proxy，按题）：median %.2f  min %.2f  max %.2f"
          % (ov[len(ov)//2], ov[0], ov[-1]))
    print()
    print("%-22s %10s %10s %10s" % ("量", "真实读集合", "代理(前6)", "差"))
    rows = [("遗漏 gold 总数", "n_missed_all"),
            ("其中在 F15 窗口内", "n_missed_window"),
            ("F_10x15 成员覆盖", "in_f10"),
            ("B0' (BM25 前4)", "b0_hit")]
    for label, k in rows:
        rv, pv = agg["real"][k], agg["proxy"][k]
        print("%-22s %10d %10d %+10d" % (label, rv, pv, pv - rv))
    print()
    for k, label in (("n_missed_window", "窗口内遗漏 gold"),):
        rv, pv = agg["real"][k], agg["proxy"][k]
        print("F_10x15 覆盖率：真实 %.1f%%  代理 %.1f%%  差 %+.1fpp"
              % (100*agg["real"]["in_f10"]/max(1,rv), 100*agg["proxy"]["in_f10"]/max(1,pv),
                 100*agg["proxy"]["in_f10"]/max(1,pv) - 100*agg["real"]["in_f10"]/max(1,rv)))
        print("B0'     恢复率：真实 %.1f%%  代理 %.1f%%"
              % (100*agg["real"]["b0_hit"]/max(1,rv), 100*agg["proxy"]["b0_hit"]/max(1,pv)))
    print()
    print("F_10x15 平均规模：真实 %.0f  代理 %.0f"
          % (agg["real"]["f10_size"]/tasks, agg["proxy"]["f10_size"]/tasks))

    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1830-proxy-check"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(json.dumps(
        {"n_tasks": tasks, "real": dict(agg["real"]), "proxy": dict(agg["proxy"]),
         "overlap_median": ov[len(ov)//2]}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)


main()
