"""W18. One bit after each inspection. No change to archived predictions."""
from pathlib import Path
import json,hashlib,collections,sys
H=Path(__file__).resolve().parent
MODES=['cover','frozen','single','any','W17','quota']+['fixed_'+str(j) for j in range(6)]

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

def action(x,h,mode):
    n=len(x[0]);seen={j for j,y in h};supports=x[3]
    inside=[j for j in range(n) if j not in seen]
    outside=[j for j in range(n,n+x[5]) if j not in seen]
    if mode=='W17':outside=[]
    a=max(inside,key=lambda j:len(supports[j]),default=None);b=outside[0] if outside else None
    previous=[set(supports[j]) for j,y in (h[:10] if mode=='frozen' else h) if j<n]
    observed=set().union(*previous)
    if mode=='single':leave=all(any(set(supports[j])<=p for p in previous) for j in inside)
    elif mode=='any':leave=all(not supports[j] for j in inside)
    elif mode.startswith('fixed_'):leave=len(previous)>=10+int(mode.split('_')[1])
    else:leave=all(set(supports[j])<=observed for j in inside)
    return a,b,leave

def simulate(X,read,mode):
    hh=[start(x,lambda j:read(i,j)) for i,x in enumerate(X)]
    extra=[0]*len(X);remaining=budget=10*len(X)-sum(map(len,hh))
    while remaining:
        eligible=[]
        for i,h in enumerate(hh):
            if len(h)<len(X[i][0])+(0 if mode=='W17' else X[i][5]):
                eligible.append((any(y for j,y in h),extra[i],i))
        priority=min(eligible)[:2]
        batch=[i for ok,e,i in eligible if (ok,e)==priority][:remaining]
        choices=[action(X[i],hh[i],mode) for i in batch]
        quota=sum(flag and a is not None and b is not None for a,b,flag in choices)
        for i,(a,b,flag) in zip(batch,choices):
            if mode=='quota' and a is not None and b is not None:
                flag=quota>0;quota-=int(flag)
            j=b if b is not None and (flag or a is None) else a
            assert j is not None and j not in (q for q,y in hh[i])
            hh[i].append((j,read(i,j)));extra[i]+=1;remaining-=1
    return hh,budget

def report(X,Y,mode):
    seen=set()
    def read(i,j):
        assert (i,j) not in seen and 0<=j<len(X[i][0])+X[i][5]
        seen.add((i,j))
        return bool(Y[i][1]>>j&1)
    hh,released=simulate(X,read,mode)
    assert len(seen)==len(X)*10
    per=[sum(y for j,y in h) for h in hh]
    out=[(i,y) for i,h in enumerate(hh) for j,y in h if j>=len(X[i][0])]
    return dict(hits=sum(per),single=sum(k==n==1 for k,(n,m) in zip(per,Y)),
        multi=sum(k==n>=2 for k,(n,m) in zip(per,Y)),budget=len(seen),reallocated=released,
        off_table_reads=len(out),off_table_issues=len({i for i,y in out}),off_table_hits=sum(y for i,y in out),
        min_reads=min(map(len,hh)),max_reads=max(map(len,hh))),per

def run(phase):
    X,Y=[json.loads((H/(phase+'-'+tag+'.json')).read_bytes()) for tag in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    results={};detail={}
    for mode in MODES:
        results[mode],detail[mode]=report(X,Y,mode)
    assert len({x['reallocated'] for x in results.values()})==1
    assert results['W17']['hits']==dict(discovery=135,audit=60)[phase]
    for m,s in results.items():
        s['cover_gains']=sum(max(a-b,0) for a,b in zip(detail['cover'],detail[m]))
        s['cover_losses']=sum(max(b-a,0) for a,b in zip(detail['cover'],detail[m]))
        print(phase,m,s['hits'],s['single'],s['multi'],s['off_table_reads'],s['off_table_hits'])
    go=results['cover']['hits']>max(s['hits'] for m,s in results.items() if m!='cover') and results['cover']['multi']>=results['W17']['multi']
    data=dict(n=len(Y),targets=sum(n for n,m in Y),pool_ceiling=sum(m.bit_count() for n,m in Y),strict=go,results=results)
    print('strict',go,'pool',data['pool_ceiling'])
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1)+'\n')
    return go
if __name__=='__main__':
    for r in (H/'lock.txt').read_text().splitlines():
        h,name=r.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==h
    if run('discovery') and (H/'audit-signal.json').exists():run('audit')

