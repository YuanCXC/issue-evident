"""W24. Placement-only ablation, no re-ranking, no new model requests."""
from pathlib import Path
import json,hashlib,collections,math
from fractions import Fraction
H=Path(__file__).resolve().parent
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

def plan(X,O,read):
    # Stage one is shared by all interventions. Only previously checked items have feedback.
    seen=[start(x,lambda j:read(i,j)) for i,x in enumerate(X)]
    for _ in range(3):
        for i,h in enumerate(seen):
            if any(y for k,y in h):continue
            done={k for k,y in h}
            j=max((k for k in range(len(X[i][0])) if k not in done),key=lambda k:len(X[i][3][k]))
            h.append((j,read(i,j)))
    eligible=[i for i,h in enumerate(seen) if not any(y for j,y in h)]
    assert all(len(seen[i])==13 for i in eligible)
    remaining=10*len(X)-sum(map(len,seen))-len(eligible)
    assert 0<=remaining<=len(eligible)
    extra={}
    for i in eligible[:remaining]:
        done={j for j,y in seen[i]}
        extra[i]=max((j for j in range(len(X[i][0])) if j not in done),key=lambda k:len(X[i][3][k]))
    quota=collections.Counter(O[i][0] for i in eligible)
    miss=[not any(y for j,y in h[:10]) for h in seen];vote=[o[3] for o in O];score=[sum(map(len,x[3][:10])) for x in X]
    keys={'all13':lambda i: i not in eligible,'only10':lambda i:not miss[i],'only1':lambda i:seen[i][0][1],
          'fixed':lambda i:i,'agreement':lambda i:-vote[i],'disagreement':lambda i:vote[i],
          'low_support':lambda i:score[i],'only10_agree':lambda i:(not miss[i],-vote[i]),
          'only10_low':lambda i:(not miss[i],score[i])}
    select={}
    for m,key in keys.items():
        select[m]=sorted(i for group,k in quota.items()
                         for i in sorted((i for i,o in enumerate(O) if o[0]==group),key=key)[:k])
        assert collections.Counter(O[i][0] for i in select[m])==quota
    assert select['all13']==eligible
    return seen,miss,extra,quota,select

def exact(quota,O,could,eligible):
    ways={0:1};den=1
    for g,k in quota.items():
        group=[i for i,n in enumerate(eligible) if n and O[i][0]==g]
        N=len(group);P=sum(could[i] for i in group)
        row={j:math.comb(P,j)*math.comb(N-P,k-j) for j in range(max(0,k+P-N),min(k,P)+1)}
        assert sum(row.values())==math.comb(N,k)
        nxt=collections.Counter()
        for j,u in row.items():
            for s,v in ways.items():nxt[j+s]+=u*v
        ways=nxt;den*=math.comb(N,k)
    assert sum(ways.values())==den
    return {j:Fraction(n,den) for j,n in sorted(ways.items())}

def run(phase):
    X,Y,O,F=[json.loads((H/(phase+'-'+s+'.json')).read_bytes()) for s in ('signal','evaluation','offers','feedback')]
    assert len(X)==len(Y)==len(O)==len(F)==dict(discovery=177,audit=86)[phase]
    seen,miss,extra,quota,select=plan(X,O,lambda i,j:bool(Y[i][1]>>j&1))
    assert sum(map(len,seen))+len(extra)+sum(quota.values())==10*len(X)
    outcomes={}
    for source,k in [('position_anchor',1),('nearest',2)]:
        could=[int(o[k] in f) for o,f in zip(O,F)]
        prefix=[sum(y for j,y in h)+int(i in extra and Y[i][1]>>extra[i]&1) for i,h in enumerate(seen)]
        assert sum(prefix)==dict(discovery=135,audit=60)[phase]
        res={};root=set(select['all13'])
        for m,indices in select.items():
            group=set(indices)
            per=[a+int(i in group)*could[i] for i,a in enumerate(prefix)]
            assert all(a<=n for a,(n,_) in zip(per,Y))
            res[m]=dict(hits=sum(per),single=sum(a==n==1 for a,(n,_) in zip(per,Y)),multi=sum(a==n>=2 for a,(n,_) in zip(per,Y)),
                nominated_hits=sum(per)-sum(prefix),moved=len(root-group),gains_for_13=sum(could[i] for i in root-group),
                losses_for_13=sum(could[i] for i in group-root))
        test=res['all13']['nominated_hits']
        checks={}
        for name,b in [('all',[True]*len(X)),('after_ten',miss)]:
            pmf=exact(quota,O,could,b)
            tail=sum((v for j,v in pmf.items() if j>=test),Fraction(0))
            checks[name]=dict(n=sum(b),possible=sum(v for i,v in enumerate(could) if b[i]),tail=float(tail),fraction=str(tail),
                mean=float(sum(j*v for j,v in pmf.items())),distribution={j:float(v) for j,v in pmf.items()})
        outcomes[source]=dict(results=res,assignment=checks)
        print(phase,source,{k:v['nominated_hits'] for k,v in res.items()})
        print({k:(v['n'],v['possible'],v['mean'],v['tail']) for k,v in checks.items()})
    s=outcomes['position_anchor']['results']
    strict=s['all13']['hits']>max(v['hits'] for k,v in s.items() if k!='all13') and s['all13']['multi']>=dict(discovery=15,audit=5)[phase]
    data=dict(n=len(Y),targets=sum(n for n,m in Y),budget=10*len(X),prefix=sum(map(len,seen)),remaining_inside=len(extra),
        remaining_outside=sum(quota.values()),quota=dict(quota),outcomes=outcomes,strict=strict)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    return strict
if __name__=='__main__':
    for l in (H/'lock.txt').read_text().splitlines():
        a,p=l.split();assert a==hashlib.sha256((H/p).read_bytes()).hexdigest()
    print('strict',all([run('discovery'),run('audit')]))

