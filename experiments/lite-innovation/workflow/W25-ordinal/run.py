"""W25. All non-prefix exposures are chosen from one initial reply per issue."""
from pathlib import Path
import collections,json,hashlib,math
H=Path(__file__).resolve().parent
MODES=['file','uniform','order','parent','inside','nearest','original']+['extra_'+str(i) for i in range(10)]

def reply(i,read):
    for j in range(10):
        if read(i,j):return j+1
    return 0

def choose(X,O,A,mode):
    # A contains a single value per question. No label arrays or callbacks here.
    assert len(X)==len(O)==len(A) and all(0<=k<=10 for k in A)
    yes=[i for i,k in enumerate(A) if k];no=[i for i,k in enumerate(A) if not k]
    output=[list(range(k or 10)) for k in A]
    def extra(i):
        k=A[i];f=X[i][1 if mode=='parent' else 0]
        return min(10-k,sum(v==f[k-1] for v in f[k:]))
    quota={i:extra(i) for i in yes}
    if mode in ['uniform','order']:
        n=sum(quota.values());quota={i:0 for i in yes}
        for _ in range(9):
            for i in yes:
                if n and quota[i]+A[i]<10:quota[i]+=1;n-=1
        assert n==0
    if mode.startswith('extra_'):quota={i:min(10-A[i],int(mode.split('_')[1])) for i in yes}
    if mode=='original':quota={i:10-A[i] for i in yes}
    for i in yes:
        k=A[i];f,parent,line=X[i][:3]
        def priority(j):
            if mode in ['order','original']:return (j,)
            if f[j]!=f[k-1]:return (1,j)
            lo,hi=sorted([line[j],line[k-1]])
            block=any(f[t]==f[j] and lo<line[t]<hi for t in range(k-1))
            return (0,int(mode=='parent' and parent[j]!=parent[k-1]),block,hi-lo,j)
        output[i]+=sorted(range(k,len(f)),key=priority)[:quota[i]]
    reserved=sum(quota.values())
    balance=spare=10*len(X)-sum(map(len,output))
    pool={}
    for i in no:
        width=len(X[i][0]);support=X[i][3]
        p=[] if mode=='inside' else [width+O[i][2 if mode=='nearest' else 1]]
        pool[i]=p+sorted(range(10,width),key=lambda j:-len(support[j]))
    while balance:
        pending=[i for i in no if pool[i]]
        if not pending:
            for i in yes:
                pool[i]=[j for j in range(len(X[i][0])) if j not in output[i]]
            pending=[i for i in yes if pool[i]]
        assert pending
        for i in pending[:balance]:output[i].append(pool[i].pop(0));balance-=1
    assert all(len(row)==len(set(row)) for row in output)
    assert sum(map(len,output))==10*len(X)
    return output,reserved,spare
def run(phase):
    X,Y,O,F=[json.loads((H/(phase+'-'+s+'.json')).read_bytes()) for s in ('signal','evaluation','offers','feedback')]
    assert len(X)==len(Y)==len(O)==len(F)==dict(discovery=177,audit=86)[phase]
    inspected=[0]*len(X)
    def reveal(i,j):
        assert j==inspected[i]
        inspected[i]+=1
        return bool(Y[i][1]&(1<<j))
    A=[reply(i,reveal) for i in range(len(X))]
    assert inspected==[a or 10 for a in A]
    slates={m:choose(X,O,A,m) for m in MODES}
    # No more oracle use for scheduling; evaluate the sealed lists together.
    digest=hashlib.sha256(json.dumps(slates,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    res={};records={}
    for mode,(orders,reserve,spare) in slates.items():
        selected=[]
        for i,row in enumerate(orders):
            n=len(X[i][0])
            assert row[:inspected[i]]==list(range(inspected[i]))
            marks={j for j in row if (bool(Y[i][1]>>j&1) if j<n else j-n in F[i])}
            assert len(marks)<=Y[i][0]
            selected.append(marks)
        records[mode]=selected
        per=list(map(len,selected))
        res[mode]=dict(hits=sum(per),single=sum(k==n==1 for k,(n,m) in zip(per,Y)),
            multi=sum(k==n>=2 for k,(n,m) in zip(per,Y)),reserve=reserve,spare=spare,
            outside=sum(j>=len(X[i][0]) for i,row in enumerate(orders) for j in row),
            recovered_outside=sum(j>=len(X[i][0]) for i,row in enumerate(selected) for j in row),
            file_gain=sum(len(a-b) for a,b in zip(records['file'],selected)),file_loss=sum(len(b-a) for a,b in zip(records['file'],selected)),
            min_reads=min(map(len,orders)),max_reads=max(map(len,orders)))
        s=res[mode];print(phase,mode,s['hits'],s['single'],s['multi'],reserve,spare,s['outside'],s['file_gain'],s['file_loss'])
    assert len({res[k]['reserve'] for k in ('file','uniform','order','inside','nearest')})==1
    ref=res['file']
    allocation=all(ref['hits']>v['hits'] and ref['multi']>=v['multi'] for k,v in res.items() if k not in ('file','inside','nearest'))
    proposal=all(ref['hits']>res[k]['hits'] for k in ('inside','nearest'))
    data=dict(n=len(Y),targets=sum(n for n,m in Y),budget=10*len(Y),prefix=sum(inspected),replies=len(A),no_match=A.count(0),
              histogram=dict(collections.Counter(A)),slate_digest=digest,results=res,allocation_pass=allocation,proposal_pass=proposal)
    print('prefix',sum(inspected),'replies',len(A),'tests',allocation,proposal)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
    return allocation and proposal
if __name__=='__main__':
    for l in (H/'lock.txt').read_text().splitlines():
        a,p=l.split();assert a==hashlib.sha256((H/p).read_bytes()).hexdigest()
    print('strict',all([run('discovery'),run('audit')]))

