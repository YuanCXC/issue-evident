"""W19. Re-open an implementation path only after thirteen failed inspections."""
from pathlib import Path
import json,hashlib,collections
H=Path(__file__).resolve().parent
MODES=['full','ten','thirteen','nonunique','both','no_text','nearest','literal','reverse']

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

def choose(x,h,mode):
    n=len(x[0]);seen=[j for j,v in h];assert not any(v for j,v in h)
    if len(h)<13:
        return max((k for k in range(n) if k not in seen),key=lambda j:len(x[3][j]))
    assert len(h)<23
    pool=x[5];available=[n+j for j in range(len(pool)) if n+j not in seen]
    history=set(seen[:10] if mode=='ten' else seen[:13] if mode=='thirteen' else seen)
    def key(j):
        near,lex,fwd,loose,bwd=pool[j-n]
        if mode=='nearest':return (0,near)
        if mode=='literal':return (0,lex)
        src=set(fwd)
        if mode=='nonunique':src=set(loose)
        if mode=='reverse':src=set(bwd)
        if mode=='both':src.update(bwd)
        votes=len(history & src)
        return (-votes,lex if votes and mode!='no_text' else near)
    return min(available,key=key)

def simulate(X,read,mode):
    hh=[start(x,lambda j:read(i,j)) for i,x in enumerate(X)]
    extra=[0]*len(X);remaining=budget=10*len(X)-sum(map(len,hh))
    while remaining:
        e,i=min((extra[k],k) for k,h in enumerate(hh) if not any(v for j,v in h))
        j=choose(X[i],hh[i],mode)
        assert j not in {a for a,y in hh[i]}
        hh[i].append((j,read(i,j)));extra[i]+=1;remaining-=1
    return hh,budget
def run(phase):
    X,Y=[json.loads((H/(phase+'-'+tag+'.json')).read_bytes()) for tag in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    results={};detail={};views={}
    for mode in MODES:
        seen=set()
        def read(i,j):
            assert (i,j) not in seen and 0<=j<len(X[i][0])+len(X[i][5])
            seen.add((i,j));return bool(Y[i][1]>>j&1)
        hh,released=simulate(X,read,mode)
        assert len(seen)==len(X)*10
        per=[sum(y for j,y in h) for h in hh];detail[mode]=per
        out=[(i,y) for i,h in enumerate(hh) for j,y in h if j>=len(X[i][0])]
        views[mode]=[tuple(j for j,y in h if j>=len(X[i][0])) for i,h in enumerate(hh)]
        results[mode]=dict(hits=sum(per),single=sum(k==n==1 for k,(n,m) in zip(per,Y)),
            multi=sum(k==n>=2 for k,(n,m) in zip(per,Y)),budget=len(seen),reallocated=released,
            off_table_reads=len(out),off_table_issues=len({i for i,y in out}),off_table_hits=sum(y for i,y in out),
            min_reads=min(map(len,hh)),max_reads=max(map(len,hh)))
    assert len({x['reallocated'] for x in results.values()})==1
    if phase=='discovery':
        assert results['nearest']['hits']==137 and results['nearest']['off_table_hits']==2
    for m,s in results.items():
        s['full_gains']=sum(max(a-b,0) for a,b in zip(detail['full'],detail[m]))
        s['full_losses']=sum(max(b-a,0) for a,b in zip(detail['full'],detail[m]))
        s['different_lists']=sum(a!=b for a,b in zip(views['full'],views[m]))
        print(phase,m,s['hits'],s['single'],s['multi'],s['off_table_reads'],s['off_table_hits'],s['different_lists'])
    old=dict(discovery=(135,15),audit=(60,5))[phase]
    go=results['full']['hits']>max([s['hits'] for m,s in results.items() if m!='full']+[old[0]]) and results['full']['multi']>=old[1]
    data=dict(n=len(Y),targets=sum(n for n,m in Y),W17=dict(hits=old[0],multi=old[1]),strict=go,results=results)
    print('strict',go)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1)+'\n')
    return go
if __name__=='__main__':
    for r in (H/'lock.txt').read_text().splitlines():
        h,name=r.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==h
    if run('discovery') and (H/'audit-signal.json').exists():run('audit')

