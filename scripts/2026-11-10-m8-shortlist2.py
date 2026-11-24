
"""短名单最终选型（零调用）：天花板由**成员覆盖**决定，不是选择深度。

因为每题窗口内 missed gold 多为 1 个，K>=2 时 oracle 恒等于成员覆盖。
故「短名单里有没有 gold」是整个 B2 实验的理论天花板，必须先把它做高。

本脚本比四种列表组织：
  B_30        issue-BM25 前 30（扁平）
  F_5x15      15 个窗口文件各取 BM25 前 5（按文件分组，共 <=75）
  F_10x15     每文件前 10（<=150）
  U_30F5      B_30 ∪ F_5x15
对每种报：平均大小、成员覆盖、K=4 下 oracle。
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
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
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
            cnts.append(Counter(tk)); lens.append(max(1, len(tk)))
        bm = pool.BM25(cnts, lens)
        sc = bm.score_query(list(terms))
        order = sorted(range(len(cand)), key=lambda i: (-sc[i], i))
        ranked = [cand[i] for i in order]

        def key(f): return (f["path"], f["qname"])
        b30 = [key(f) for f in ranked[:30]]
        byf = defaultdict(list)
        for f in ranked: byf[f["path"]].append(f)
        # 按文件内名次取：每文件前 5
        f5 = []
        for p, fs in byf.items():
            f5.extend(key(x) for x in fs[:5])
        f10 = []
        for p, fs in byf.items():
            f10.extend(key(x) for x in fs[:10])
        u = list(dict.fromkeys(b30 + f5))
        rows.append({"iid": iid, "missed": missed, "B_30": b30, "F_5x15": f5,
                     "F_10x15": f10, "U_30F5": u, "n_files": len(byf)})
        P.close()

    tot = sum(len(r["missed"]) for r in rows)
    totfiles = sum(r["n_files"] for r in rows)/len(rows)
    print("tasks:", len(rows), " in-window missed gold:", tot,
          " 窗口内平均文件数(有未读函数的):", round(totfiles,1))
    print()
    print("%-10s %8s %10s %10s" % ("方案", "平均规模", "成员覆盖", "K=4 oracle"))
    out = {}
    for name in ("B_30", "F_5x15", "F_10x15", "U_30F5"):
        sizes = [len(r[name]) for r in rows]
        members = sum(len([k for k in r[name] if k in r["missed"]]) for r in rows)
        orc = sum(min(4, len([x for x in r[name] if x in r["missed"]])) for r in rows)
        out[name] = {"avg_size": sum(sizes)/len(rows), "members": members, "oracle_k4": orc}
        print("%-10s %8.0f %9.1f%% %9.1f%%" % (name, sum(sizes)/len(rows),
              100*members/tot, 100*orc/tot))
    print()
    print("B0' 在 U_30F5 内取 BM25 前 4 的恢复：", end=" ")
    h = 0
    for r in rows:
        h += len([k for k in r["B_30"][:4] if k in r["missed"]])
    print("%d/%d = %.1f%%" % (h, tot, 100*h/tot))
    dest = ROOT/"runs/early-probes/009-mechanism-library/20261110T1725-shortlist2"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"n_tasks": len(rows), "n_missed": tot, "schemes": out},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)

main()
