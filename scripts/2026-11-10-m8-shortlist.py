
"""短名单构造方案对比（零调用）：B1/B2 都要在**模型看得见的列表**里选，
所以短名单的 oracle 上界 = 整个 B2 实验的理论天花板。

四个方案，都只从「F15 窗口内、第一轮未读」的函数里取：
  S1_bm25_M      issue-BM25 前 M
  S2_filegroup   已读文件全部函数 + 其余窗口文件各取 BM25 前 3（按文件分组呈现）
  S3_union       S1 ∪ S2
  S4_namehit     窗口内 qname 与 issue 词项有交集的函数（词面锚点路）

对每个方案报：短名单覆盖多少 missed gold（成员上界），
以及 K=2/4/8 下的 oracle 恢复。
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
BIG = 10**9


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
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        read_files = {f["path"] for f in read_funcs}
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

        s1 = ranked[:30]
        # S2: 已读文件全取 + 其余文件各取前 3
        byfile = defaultdict(list)
        for f in ranked: byfile[f["path"]].append(f)
        s2 = []
        for p, fs in byfile.items():
            s2.extend(fs if p in read_files else fs[:3])
        s3 = list({(f["path"], f["qname"]): f for f in (s1 + s2)}.values())
        iss = set(terms)
        s4 = [f for f in ranked if set(pool.tokenize_text(f["qname"] or "")) & iss][:30]

        def keys(lst): return [(f["path"], f["qname"]) for f in lst]
        rows.append({"iid": iid, "missed": missed,
                     "S1": keys(s1), "S2": keys(s2), "S3": keys(s3), "S4": keys(s4)})
        P.close()

    tot = sum(len(r["missed"]) for r in rows)
    print("tasks:", len(rows), " in-window missed gold:", tot)
    print()
    print("%-12s %7s %7s  %s" % ("方案", "名单大小", "成员覆盖", "oracle K=2 / 4 / 8"))
    for name in ("S1", "S2", "S3", "S4"):
        sizes = [len(r[name]) for r in rows]
        members = sum(len([k for k in r[name] if k in r["missed"]]) for r in rows)
        line = "%-12s %7.0f %6.1f%%  " % (name, sum(sizes)/len(sizes), 100*members/tot)
        for k in (2, 4, 8):
            o = sum(min(k, len([x for x in r[name] if x in r["missed"]])) for r in rows)
            line += "%5.1f%% " % (100*o/tot)
        print(line)
    dest = ROOT/"runs/early-probes/009-mechanism-library/20261110T1715-shortlist"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps({"n_tasks": len(rows), "n_missed": tot,
        "schemes": {n: {"avg_size": sum(len(r[n]) for r in rows)/len(rows),
                        "members": sum(len([k for k in r[n] if k in r["missed"]]) for r in rows)}
                    for n in ("S1","S2","S3","S4")}}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("->", dest)


main()
