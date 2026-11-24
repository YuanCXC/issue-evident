
import json, sys, re
from pathlib import Path
ROOT = Path(r"E:\Code_Personal\Subject\evident")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT/"scripts"))
sys.stdout.reconfigure(encoding="utf-8")
import importlib.util
spec = importlib.util.spec_from_file_location("d", ROOT/"scripts/2026-11-10-m8-b12-driver.py")
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)

recs = d.load_firstread(ROOT/"runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300")
gold = d.gold_map()
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
def bare(qn): return qn.split(".")[-1]

rows=[]
for r in recs:
    tgt = d.targets_of(gold, r["iid"])
    if not tgt: continue
    sc0 = d.score_set(r, tgt, [])
    if sc0["n_pool_gold"]==0: continue
    bodies = d.fetch_bodies(r["iid"], r.get("read_keys") or [])
    read_ids = set(ID.findall("".join(t for _,t,_,_ in bodies)))
    sl = r.get("shortlist") or []
    scored=[(bare(x["qname"]) in read_ids, x["bm25_rank_in_window"], (x["path"],x["qname"])) for x in sl]
    keys=[z[2] for z in sorted(scored, key=lambda z:(not z[0], z[1]))[:d.K]]
    pool={tuple(k) for k in sc0["pool"]}
    rows.append({"iid": r["iid"], "n_pool": sc0["n_pool_gold"],
                 "n_reach": sum(1 for k in pool if bare(k[1]) in read_ids),
                 "b0_hit": d.score_set(r,tgt,[k for k,_ in d.b0_prime(r)])["n_hit"],
                 "bl_hit": d.score_set(r,tgt,keys)["n_hit"],
                 "n_inbody": sum(1 for z in scored if z[0])})
    print("  %s pool=%d reach=%d b0=%d bl=%d inbody=%d" % (r["iid"], rows[-1]["n_pool"], rows[-1]["n_reach"], rows[-1]["b0_hit"], rows[-1]["bl_hit"], rows[-1]["n_inbody"]), flush=True)

N=len(rows); D=sum(x["n_pool"] for x in rows)
print()
print("RESULT 题数=%d pool_gold=%d" % (N,D))
print("reach(名字在已读体中) = %d/%d = %.1f%%" % (sum(x["n_reach"] for x in rows), D, 100.0*sum(x["n_reach"] for x in rows)/D))
print("B0p = %d/%d = %.1f%%" % (sum(x["b0_hit"] for x in rows), D, 100.0*sum(x["b0_hit"] for x in rows)/D))
print("B2lite = %d/%d = %.1f%%" % (sum(x["bl_hit"] for x in rows), D, 100.0*sum(x["bl_hit"] for x in rows)/D))
w=sum(1 for x in rows if x["bl_hit"]>x["b0_hit"]); l=sum(1 for x in rows if x["bl_hit"]<x["b0_hit"])
print("B2lite 赢 %d 输 %d 平 %d  McNemar p=%.4f" % (w,l,N-w-l,d.mcnemar_p(l,w)))
print("inbody 候选数为 0 的题: %d/%d" % (sum(1 for x in rows if x["n_inbody"]==0), N))
json.dump(rows, open(ROOT/"runs/early-probes/009-mechanism-library/b2lite-probe.json","w"), ensure_ascii=False)
