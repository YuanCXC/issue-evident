"""W26. Boolean answer per issue; charge every card including the entire query group."""
import collections,json,hashlib
from fractions import Fraction
from pathlib import Path
H=Path(__file__).resolve().parent
MODES=['full','mass','count_release','release','first','count','inside','nearest','original']
MODES+=[f'{name}_{k}' for k in range(1,11) for name in ('prefix','stop')]

def query(x,m):
    if m=='original':return []
    if m.startswith(('prefix_','stop_')):return list(range(int(m.split('_')[1])))
    f=x[0];files=list(dict.fromkeys(f[:10]))
    def val(k):
        ranks=[j+1 for j in range(10) if f[j]==k]
        mass=sum(Fraction(1,j) for j in ranks);room=1+max(0,10-f.count(k))
        if m=='mass':return mass
        if m=='count_release':return len(ranks)*room
        if m=='release':return room
        if m=='first':return -min(ranks)
        if m=='count':return len(ranks)
        return mass*room
    winner=max(files,key=val)
    return [j for j in range(10) if f[j]==winner]

def choose(X,O,groups,yes,m):
    assert len(X)==len(O)==len(groups)==len(yes)
    assert all(type(v)==bool for v in yes)
    output=[];pool={}
    for i,(x,q,y) in enumerate(zip(X,groups,yes)):
        f,_,line=x[:3]
        if not y:
            h=q+[j for j in range(10) if j not in q]
            outside=[] if m=='inside' else [len(f)+O[i][2 if m=='nearest' else 1]]
            pool[i]=outside+sorted(range(10,len(f)),key=lambda k:-len(x[3][k]))
        else:
            candidates=[j for j in range(len(f)) if j not in q and any(f[j]==f[k] for k in q)]
            def cost(j):return min(abs(line[j]-line[k]) for k in q if f[j]==f[k])
            h=q if m.startswith('stop_') else q+sorted(candidates,key=cost)[:10-len(q)]
        output.append(h)
    balance=spare=10*len(X)-sum(map(len,output))
    while balance:
        pending=[i for i in pool if pool[i]]
        if not pending:
            pool={i:[j for j in range(len(x[0])) if j not in output[i]] for i,x in enumerate(X)}
            pending=[i for i in pool if pool[i]]
        assert pending
        for i in pending[:balance]:output[i].append(pool[i].pop(0));balance-=1
    assert sum(map(len,output))==10*len(X)
    for h,q in zip(output,groups):
        assert h[:len(q)]==q and len(set(h))==len(h)
    return output,spare

def run(phase):
    X,Y,O,F=[json.loads((H/(phase+'-'+s+'.json')).read_bytes()) for s in ('signal','evaluation','offers','feedback')]
    assert len(X)==len(Y)==len(O)==len(F)==dict(discovery=177,audit=86)[phase]
    data={};pred={};queries={}
    def reply(i,q):
        assert q and len(q)==len(set(q)) and all(0<=k<10 for k in q)
        return bool(Y[i][1]&sum(1<<k for k in q))
    for m in MODES:
        q=[query(x,m) for x in X]
        yes=[reply(i,row) if row else False for i,row in enumerate(q)]
        views,spare=choose(X,O,q,yes,m)
        pred[m]=views;queries[m]=q
        data[m]=dict(queries=sum(bool(row) for row in q),positive=sum(yes),before=sum(map(len,q)),
            after=10*len(X)-sum(map(len,q)),released=spare,min_inspected=min(map(len,views)),max_inspected=max(map(len,views)),
            query_changes=sum(a!=b for a,b in zip(queries['full'],q)))
    digest=hashlib.sha256(json.dumps(pred,separators=(',',':'),sort_keys=True).encode()).hexdigest()
    sets={}
    for m,views in pred.items():
        hits=[{j for j in h if (Y[i][1]>>j&1 if j<len(X[i][0]) else j-len(X[i][0]) in F[i])} for i,h in enumerate(views)]
        sets[m]=hits
        s=data[m]
        s.update(hits=sum(map(len,hits)),single=sum(len(z)==n==1 for z,(n,mask) in zip(hits,Y)),
                 multi=sum(len(z)==n>=2 for z,(n,mask) in zip(hits,Y)),
                 full_gain=sum(len(a-b) for a,b in zip(sets['full'],hits)),
                 full_loss=sum(len(b-a) for a,b in zip(sets['full'],hits)),
                 table_outside=sum(j>=len(X[i][0]) for i,h in enumerate(views) for j in h),
                 hits_outside=sum(j>=len(X[i][0]) for i,h in enumerate(hits) for j in h))
        print(phase,m,s['hits'],s['multi'],s['positive'],s['before'],s['released'],s['query_changes'])
    top=data['full']
    query_pass=top['hits']>max(v['hits'] for k,v in data.items() if k not in ['full','inside','nearest']) and top['multi']>=data['original']['multi']
    source_pass=top['hits']>max(data['inside']['hits'],data['nearest']['hits'])
    out=dict(n=len(X),targets=sum(n for n,k in Y),budget=10*len(X),results=data,slates=digest,query_pass=query_pass,source_pass=source_pass)
    print('tests',query_pass,source_pass)
    (H/(phase+'-results.json')).write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
if __name__=='__main__':
    for line in (H/'lock.txt').read_text().splitlines():
        a,name=line.split();assert hashlib.sha256((H/name).read_bytes()).hexdigest()==a
    for phase in ('discovery','audit'):run(phase)

