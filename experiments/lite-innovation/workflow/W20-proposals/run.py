"""W20. Masked review logic; same action budget, distinct proposal families."""
from pathlib import Path
import json,hashlib,itertools
H=Path(__file__).resolve().parent
MODES=['full','no_debit','anonymous','no_norm','votes']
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

def offer(x,h,mode):
    P=x[5];rejected=set(j for j,y in h)
    options=[q for q in dict.fromkeys(P) if q not in rejected]
    if not options:return None
    if isinstance(mode,tuple):
        return 0,next(P[k] for k in [*mode,*range(10)] if P[k] in options)
    def score(q):
        total=0
        for family in (P[:5],P[5:9]):
            n=len(family)
            balance=n if mode in ('votes','no_debit') else sum(j not in rejected for j in family)
            # exact common denominator 400 for all family shares
            denom=n if mode in ('votes','no_norm') else n*n
            total+=family.count(q)*balance*(400//denom)
        return total
    j=max(options,key=score)
    return (0 if mode=='anonymous' else score(j)),j

def simulate(X,read,mode):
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
    entry=eligible()
    for i in entry[:remaining]:
        a=offer(X[i],hh[i],mode)
        assert len(hh[i])==13 and a
        inspect(i,a[1])
    second=[]
    for i in eligible():
        a=offer(X[i],hh[i],mode)
        if a:second.append((-a[0],i,a[1]))
    for _,i,j in sorted(second)[:remaining]:inspect(i,j)
    tail=remaining
    while remaining:
        eligible_now=eligible()
        assert eligible_now
        for i in eligible_now[:remaining]:
            seen={j for j,y in hh[i]};j=next(k for k in range(len(X[i][0])) if k not in seen)
            inspect(i,j)
    return hh,budget,entry,tail

def run(phase):
    X,Y=[json.loads((H/(phase+'-'+tag+'.json')).read_bytes()) for tag in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    results={};detail={};views={};proposals=set();entry0=None
    for mode in MODES+list(itertools.permutations(range(10),2)):
        name=mode if isinstance(mode,str) else '%d_%d'%mode
        seen=set()
        def read(i,j):
            assert (i,j) not in seen and (0<=j<len(X[i][0]) or j in X[i][5])
            seen.add((i,j));return bool(Y[i][1]>>j&1)
        hh,released,entry,tail=simulate(X,read,mode)
        if entry0 is None:entry0=entry
        assert entry==entry0 and len(seen)==len(X)*10
        per=[sum(y for j,y in h) for h in hh];detail[name]=per
        out=[(i,y) for i,h in enumerate(hh) for j,y in h if j>=len(X[i][0])]
        views[name]=[tuple(j for j,y in h if j>=len(X[i][0])) for i,h in enumerate(hh)]
        results[name]=dict(hits=sum(per),single=sum(k==n==1 for k,(n,m) in zip(per,Y)),
            multi=sum(k==n>=2 for k,(n,m) in zip(per,Y)),budget=len(seen),reallocated=released,
            off_table_reads=len(out),off_table_issues=len({i for i,y in out}),off_table_hits=sum(y for i,y in out),fallback=tail)
    assert len({x['reallocated'] for x in results.values()})==1
    for m,s in results.items():
        s['full_gains']=sum(max(a-b,0) for a,b in zip(detail['full'],detail[m]))
        s['full_losses']=sum(max(b-a,0) for a,b in zip(detail['full'],detail[m]))
        s['different_lists']=sum(a!=b for a,b in zip(views['full'],views[m]))
    old=dict(discovery=(135,15,137),audit=(60,5,0))[phase]
    # A separate W18 nearest reference is required before any audit-stage positive claim.
    go=results['full']['hits']>max([s['hits'] for m,s in results.items() if m!='full']+[old[0],old[2]]) and results['full']['multi']>=old[1]
    possible=sum(any(Y[i][1]>>j&1 for j in set(X[i][5])) for i in entry0)
    data=dict(n=len(Y),targets=sum(n for n,m in Y),pool_eligible=len(entry0),outside_possible=possible,strict_dev=go if phase=='discovery' else None,results=results)
    best=max(results[k]['hits'] for k in results if k not in MODES)
    print(phase,'strict precheck',go,'eligible',len(entry0),'pool',possible)
    for k in MODES:print(k,results[k])
    print('strongest fixed',best,[k for k in results if k not in MODES and results[k]['hits']==best])
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1)+'\n')
    return go
if __name__=='__main__':
    for r in (H/'lock.txt').read_text().splitlines():
        h,name=r.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==h
    if run('discovery') and (H/'audit-signal.json').exists():run('audit')

