"""决定性测试：多查询的增益到底来自「拆解」，还是只来自「标题单独查一次」？

线索：粒度审计里 loo_title = -6.99pp，去掉标题后 35.48% 甚至低于单查询基线 36.29%。
说明增益几乎全部集中在 title 这一条上。若 title_only ≈ rrf_coarse，
那么「多变体查询」这个机制应改名为「标题加权」，接入方式完全不同。
"""
import json, gc, heapq, os, re, sys, time
from collections import Counter, defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")
import evaluate as E, pool as P0, p1_access as P1

KS = [6, 10, 20, 40]
LIST_TOP = 40

def is_test(p):
    s = p.split("/")
    if any(x in ("test","tests","testing") for x in s[:-1]): return True
    b = s[-1]
    return b.startswith("test_") or b.endswith("_test.py") or b=="test.py" or b.startswith("conftest")

TICK = chr(96); FENCE = TICK*3
SECTION_RE = re.compile(r"^\s*#{1,6}\s*(.+?)\s*$", re.M)
FENCE_RE = re.compile(FENCE + r"[a-zA-Z0-9_+-]*\n(.*?)" + FENCE, re.S)

def sections(body):
    out=[]; pos=0
    for m in SECTION_RE.finditer(body):
        if m.start()>pos:
            c=body[pos:m.start()].strip()
            if c: out.append(c)
        nxt=SECTION_RE.search(body,m.end()); end=nxt.start() if nxt else len(body)
        c=body[m.end():end].strip()
        if c: out.append(c)
        pos=end
    if pos<len(body):
        t=body[pos:].strip()
        if t: out.append(t)
    return out

def build(w, allf):
    meta=[]; cnts=[]
    for f in allf:
        if is_test(f["path"]): continue
        b = w.read_function(f, max_lines=None) or ""
        tk = P0.tokenize_text(f["qname"] or "")*2 + P0.tokenize_text(b)
        if not tk: continue
        meta.append(f); cnts.append(Counter(tk))
    return meta, (P0.BM25(cnts,[max(1,sum(c.values())) for c in cnts]) if meta else None)

def rl(meta, bm, q, top=LIST_TOP):
    t = P0.tokenize_text(q)
    if not t or bm is None: return []
    sc = bm.score_query(t)
    idx = heapq.nsmallest(top, range(len(meta)), key=lambda i:(-sc[i], meta[i]["path"], meta[i]["qname"]))
    return [((meta[i]["path"], meta[i]["qname"]), sc[i]) for i in idx]

def rrf(lists, k=60, top=LIST_TOP):
    acc = defaultdict(float)
    for l in lists:
        for pos,(key,_s) in enumerate(l,1): acc[key] += 1.0/(k+pos)
    return [k_ for k_,_ in sorted(acc.items(), key=lambda kv:(-kv[1],kv[0]))][:top]

def mcnemar(a,b):
    w=l=t=0
    for x,y in zip(a,b):
        if y>x: w+=1
        elif y<x: l+=1
        else: t+=1
    n=w+l
    if n==0: return w,l,t,1.0
    import math
    p = sum(math.comb(n,i) for i in range(min(w,l)+1))/2**n*2
    return w,l,t,min(1.0,p)

gold = E.load_gold(P0.lite_ids())
iids = sorted([i for i in gold if gold[i]["targets"]])
ARMS = ["single_full","title_only","rrf_coarse","rrf_title_section","full_plus_title3"]
res = {a:{K:0 for K in KS} for a in ARMS}
per = {a:{} for a in ARMS}
tot=0; done=0; t0=time.time()
for n,iid in enumerate(iids,1):
    w=None
    try:
        terms, text = P0.issue_terms(iid)
        w = P1.P1World(iid); w.build(terms)
        meta, bm = build(w, w.all_functions())
        if not meta: continue
        tg = {(a,b) for a,b in gold[iid]["targets"]}
        tot += len(tg); done += 1
        body = text or ""
        first = ""
        for line in body.splitlines():
            if line.strip(): first=line.strip(); break
        secs = sections(body)
        lst_full = rl(meta,bm,body)
        lst_title = rl(meta,bm,first) if first else []
        lst_secs = [rl(meta,bm,s[:1200]) for s in secs]
        lst_rest = [lst_title] + lst_secs
        preds = {
            "single_full": lst_full,
            "title_only": lst_title,
            "rrf_coarse": rrf(lst_rest),
            "rrf_title_section": rrf(lst_rest),
            "full_plus_title3": rl(meta,bm,(first+" ")*3 + " " + body),
        }
        for a in ARMS:
            pr = preds[a]
            prk = [x[0] if isinstance(x,tuple) and isinstance(x[0],tuple) else x for x in pr]
            for K in KS: res[a][K] += len(set(prk[:K]) & tg)
            per[a][iid] = len(set(prk[:10]) & tg)
    finally:
        if w is not None: w.close()
        del w; gc.collect()
    if n % 50 == 0:
        import pool as _P
        print("  %3d/%d cache=%d %.0fs" % (n,len(iids),len(_P.Pool._cache),time.time()-t0), flush=True)

print()
print("完成 %d 题 gold %d %.0fs" % (done,tot,time.time()-t0))
print("%-20s %8s %8s %8s %8s" % ("臂","K=6","K=10","K=20","K=40"))
for a in ARMS:
    print("%-20s %7.2f%% %7.2f%% %7.2f%% %7.2f%%" % (a,
        100*res[a][6]/tot,100*res[a][10]/tot,100*res[a][20]/tot,100*res[a][40]/tot))
print()
keys=list(per["single_full"])
print("=== vs single_full @10 ===")
for a in ARMS:
    if a=="single_full": continue
    w_,l_,t_,p_ = mcnemar([per["single_full"][i] for i in keys],[per[a][i] for i in keys])
    print("  %-20s %+6.2fpp  赢%3d 输%3d 平%3d p=%.4f" % (a,
        100*(res[a][10]-res["single_full"][10])/tot, w_,l_,t_,p_))
print()
print("=== 关键问题：title_only 与 rrf_coarse 差多少 ===")
d = 100*(res["rrf_coarse"][10]-res["title_only"][10])/tot
print("  rrf_coarse %.2f%% vs title_only %.2f%%  差 %+.2fpp" % (
    100*res["rrf_coarse"][10]/tot, 100*res["title_only"][10]/tot, d))
print("  -> 若差接近 0，机制应改名为「标题单独查一次」，不是「多变体拆解」")
out = ROOT/"runs/early-probes/009-mechanism-library/20261112T0930-title-test"
out.mkdir(parents=True, exist_ok=True)
(out/"summary.json").write_text(json.dumps({"tasks":done,"gold":tot,"res":res,
    "per_task_at10":per,"arms":ARMS}, ensure_ascii=False), encoding="utf-8")
print()
print("-> %s" % out)