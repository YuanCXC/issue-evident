import json, random, statistics as st
R=[json.loads(l) for l in open("runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl",encoding="utf-8")]
def fnr_flat(r,k): g=r["per_gf"]; return sum(x["global_rank"]>k for x in g)/len(g)
def fnr_h(r,tf,tg): g=r["per_gf"]; return sum(not(x["file_rank"]<=tf and x["in_file_rank"]<=tg) for x in g)/len(g)
print("tasks",len(R),"multi",sum(r["n_gold"]>=2 for r in R))
kfull=[max(x["global_rank"] for x in r["per_gf"]) for r in R]
print("flat k for full coverage: median",st.median(kfull),"p75",sorted(kfull)[int(.75*len(R))])
Ks=sorted(set([1,2,3,5,10,20,30,50,75,100,150,200,300,500,1000,2000,5000,40000]))
H=[(tf,tg) for tf in [1,2,3,5,10,20,50] for tg in [1,2,3,5,10,20,30,50,100,400]]
def crc(cal,alpha,cands,loss,size):
    n=len(cal); ok=[c for c in cands if (n/(n+1))*sum(loss(r,c) for r in cal)/n+1/(n+1)<=alpha]
    return min(ok,key=size) if ok else None
random.seed(20261109)
for alpha in [0.1,0.2,0.3,0.4]:
    out={"flat":[], "hier":[]}
    for rep in range(200):
        idx=list(range(len(R))); random.shuffle(idx); cal=[R[i] for i in idx[:196]]; te=[R[i] for i in idx[196:]]
        k=crc(cal,alpha,Ks,fnr_flat,lambda c:c)
        if k: out["flat"].append((k,sum(fnr_flat(r,k) for r in te)/len(te)))
        h=crc(cal,alpha,H,lambda r,c:fnr_h(r,*c),lambda c:c[0]*c[1])
        if h: out["hier"].append((h[0]*h[1],sum(fnr_h(r,*h) for r in te)/len(te),h))
    for m,v in out.items():
        if v: print(f"alpha={alpha} {m}: median size {st.median(x[0] for x in v)}, test FNR mean {st.mean(x[1] for x in v):.3f}, viol>{alpha}: {sum(x[1]>alpha for x in v)/len(v):.2f}, n={len(v)}", ("e.g. "+str(st.mode(x[2] for x in v))) if m=="hier" else "")
