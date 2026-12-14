"""W23. Fixed second-stage slots and same-dimensional pseudo-anchor controls on anonymous votes."""
from pathlib import Path
import json,hashlib,collections
H=Path(__file__).resolve().parent
MODES=['real','base','runner','mean','median','half','switch_runner','switch_mean','second','geometry','literal']+['swap%02d'%s for s in range(32)]

def start(x,read):
    f,_,line=x[:3];hist=[]
    while len(hist)<10:
        pos=[j for j,y in hist if y];neg=[j for j,y in hist if not y]
        if not pos:j=len(hist)
        else:
            seen={j for j,y in hist};keep={f[j] for j in pos}
            available=[j for j,key in enumerate(f) if key in keep and j not in seen]
            if not available:break
            def distance(j,k):
                if f[j]!=f[k]:return (1,0,0,j)
                lo,hi=sorted([line[j],line[k]])
                barrier=any(f[z]==f[j] and lo<line[z]<hi for z in neg)
                return (0,barrier,hi-lo,j)
            j=min(available,key=lambda j:min(distance(j,k) for k in pos))
        hist.append((j,read(j)))
    return hist

def evaluate(X,O,read,mode):
    hh=[start(x,lambda j:read(i,j)) for i,x in enumerate(X)]
    remaining=budget=10*len(X)-sum(map(len,hh))
    def inspect(i,j):
        nonlocal remaining
        assert j not in {k for k,y in hh[i]} and remaining>0
        hh[i].append((j,read(i,j)));remaining-=1
    def eligible():
        return [i for i,h in enumerate(hh) if not any(y for j,y in h)]
    for _ in range(3):
        for i in eligible()[:remaining]:
            seen={j for j,y in hh[i]}
            j=max((k for k in range(len(X[i][0])) if k not in seen),key=lambda k:len(X[i][3][k]))
            inspect(i,j)
    entry=eligible();n1=min(len(entry),remaining)
    for i in entry[:n1]:
        assert len(hh[i])==13
        inspect(i,len(X[i][0])+O[i][1])
    pending=eligible();quota=collections.Counter(O[i][0] for i in pending[:remaining])
    selected={}
    name=mode
    for group,n in quota.items():
        candidates=[i for i in pending if O[i][0]==group]
        assert all(O[i][2][name][1]==0 for i in candidates)
        for i in candidates[:n]:
            j=O[i][2][name][0];selected[i]=j
            inspect(i,len(X[i][0])+j)
    tail=remaining
    while remaining:
        residual=eligible();assert residual
        for i in residual[:remaining]:
            viewed=set(j for j,v in hh[i])
            inspect(i,next(j for j in range(len(X[i][0])) if j not in viewed))
    return hh,dict(budget=10*len(X),reallocated=budget,first=n1,second=len(selected),tail=tail,quota=dict(quota)),selected,pending

def run(phase):
    X,Y,O,F=[json.loads((H/(phase+'-'+s+'.json')).read_bytes()) for s in ('signal','evaluation','offers','feedback')]
    assert len(X)==len(Y)==len(O)==len(F)==dict(discovery=177,audit=86)[phase]
    results={};policies={};base=None
    for mode in MODES:
        seen=set()
        def read(i,j):
            assert (i,j) not in seen;seen.add((i,j))
            n=len(X[i][0])
            return bool(Y[i][1]>>j&1) if j<n else (j-n) in F[i]
        HH,record,picks,pending=evaluate(X,O,read,mode)
        assert len(seen)==10*len(X)
        if base is None:base=record
        assert base==record
        if policies:assert set(picks)==set(policies["real"][0])
        per=[sum(int(v) for j,v in h) for h in HH]
        early=sum(v for i,h in enumerate(HH) for j,v in h if j==len(X[i][0])+O[i][1])
        extra=sum(q in F[i] for i,q in picks.items())
        s=dict(hits=sum(per),single=sum(k==g==1 for k,(g,m) in zip(per,Y)),multi=sum(k==g>=2 for k,(g,m) in zip(per,Y)),
               hits_first=early,hits_second=extra)
        results[mode]=s;policies[mode]=(picks,per)
    ref,got=policies['real']
    for mode,(other,val) in policies.items():
        s=results[mode]
        s['different_issues']=len(set(ref)-set(other))
        s['different_second_on_shared']=sum(ref[i]!=other[i] for i in set(ref)&set(other))
        s['full_gain']=sum(max(x-y,0) for x,y in zip(got,val));s['full_loss']=sum(max(y-x,0) for x,y in zip(got,val))
        if not mode.startswith('swap'):print(mode,s)
    headroom=sum(bool(F[i]) for i in pending)
    offered=sum(any(k in F[i] for k,c in O[i][2].values()) for i in pending)
    performance=results['real']['hits']
    deterministic=[results[m]['hits'] for m in MODES if m!='real' and not m.startswith('swap')]
    randomized=sorted(results[m]['hits'] for m in MODES if m.startswith('swap'))
    delta=[a-b for a,b in zip(got,policies['base'][1])]
    deletions=[sum(v for v,row in zip(delta,O) if row[0]!=group) for group in sorted(set(row[0] for row in O))]
    strict=performance>max(deterministic) and performance>randomized[30] and results['real']['multi']>=results['base']['multi'] and base['second']>0
    if phase=='discovery':
        assert base['first']==59 and base['second']==42 and not base['tail']
        assert performance==140 and results['base']['hits']==139
    data=dict(n=len(Y),targets=sum(k for k,m in Y),allocation=base,results=results,remaining=len(pending),
        remaining_with_targets=headroom,with_nominated_target=offered,strict=strict,
        control_max=max(deterministic),swap95=randomized[30],swap_ge=sum(v>=performance for v in randomized),
        swap_histogram=dict(collections.Counter(randomized)),leave_repo_out_delta=[min(deletions),max(deletions)])
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    print(phase,{k:v for k,v in data.items() if k!='results'})
    return strict
if __name__=='__main__':
    for l in (H/'lock.txt').read_text().splitlines():
        a,p=l.split();assert a==hashlib.sha256((H/p).read_bytes()).hexdigest()
    print('stable',all([run('discovery'),run('audit')]))

