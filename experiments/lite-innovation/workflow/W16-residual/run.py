"""A pooled review budget with masked, per-inspection yes/no feedback."""
import json,hashlib,heapq,collections,math
from pathlib import Path
H=Path(__file__).resolve().parent
def next_slot(x,history):
    files,_,line=x[:3]
    pos=[j for j,y in history if y];seen={j for j,y in history}
    if not pos:return len(history)
    neg=[j for j,y in history if not y]
    def cost(j,q):
        if files[j]!=files[q]:return 1,0,0,j
        lo,hi=sorted((line[j],line[q]))
        border=any(files[t]==files[j] and lo<line[t]<hi for t in neg)
        return 0,border,hi-lo,j
    return min((j for j in range(len(files)) if j not in seen),key=lambda j:min(cost(j,q) for q in pos))
MODES=['novel','raw','release_at_first','order','plan_only','fixed_ten','extra_6']
def choose(x,h,m):
    if any(v for j,v in h):return next_slot(x,h)
    tokens=x[3];names=x[4];seen={j for j,v in h}
    past=set(t for j in seen for t in tokens[j])
    def value(j):
        if m=='order':return 0
        if m=='plan_only':return names[j]
        if m=='raw':return len(tokens[j])
        return len(set(tokens[j])-past)
    return max((j for j in range(len(tokens)) if j not in seen),key=value)
def execute(X,observe,m):
    N=len(X);HH=[[] for x in X];budget=10*N
    def inspect(i,j):
        nonlocal budget
        assert j not in {a for a,y in HH[i]} and budget>0
        v=observe(i,j);assert type(v)==bool
        HH[i].append((j,v));budget-=1
    if m=='extra_6':
        q=[(0,i) for i in range(N)]
        while budget:
            t,i=heapq.heappop(q);h=HH[i];inspect(i,next_slot(X[i],h))
            pos=[j for j,(_,y) in enumerate(h) if y]
            if len(h)<len(X[i][0]):
                wait=10**7 if pos and len(h)-pos[-1]-1>=6 else 1
                heapq.heappush(q,(t+wait,i))
        return HH,0
    for i,x in enumerate(X):
        h=HH[i]
        while len(h)<10:
            seen={j for j,y in h};ff={x[0][j] for j,y in h if y}
            has_frontier=any(f in ff and j not in seen for j,f in enumerate(x[0]))
            if m!='fixed_ten' and ff and (m=='release_at_first' or not has_frontier):break
            inspect(i,next_slot(x,h))
    release=budget;extra=[0]*N
    while budget:
        i=min((i for i,h in enumerate(HH) if len(h)<len(X[i][0])),key=lambda i:(any(y for j,y in HH[i]),extra[i],i))
        inspect(i,choose(X[i],HH[i],m));extra[i]+=1
    return HH,release
def measure(HH,Y):
    K=sorted(len(h) for h in HH)
    tot=sing=complete=0
    for h,(count,mask) in zip(HH,Y):
        k=sum(v for _,v in h);assert 0<=k<=count
        tot+=k;sing+=int(k==count==1);complete+=int(k==count and count>=2)
    return dict(hits=tot,single=sing,multi=complete,budget=sum(K),min=K[0],p50=K[len(K)//2],p95=K[math.ceil(.95*len(K))-1],max=K[-1],
                under10=sum(x<10 for x in K),equal10=K.count(10),over10=sum(x>10 for x in K))
def run(phase):
    X,Y=[json.loads((H/(phase+'-'+tag+'.json')).read_bytes()) for tag in ('signal','evaluation')]
    assert len(X)==len(Y)==(177 if phase=='discovery' else 86)
    report={}
    for m in MODES:
        hh,release=execute(X,lambda i,j:bool(Y[i][1]&(1<<j)),m)
        s=measure(hh,Y);s['released']=release;assert s['budget']==10*len(X)
        if phase=='discovery' and m=='fixed_ten':assert (s['hits'],s['multi'])==(128,15) and s['equal10']==177
        report[m]=s
        print(m,s)
    ok=report['novel']['hits']>max(report[m]['hits'] for m in MODES[1:]) and report['novel']['multi']>=report['fixed_ten']['multi']
    out=dict(n=len(X),targets=sum(g for g,mask in Y),methods=report,advance=ok)
    (H/(phase+'-results.json')).write_text(json.dumps(out,indent=1)+'\n')
    return ok
if __name__=='__main__':
    for l in (H/'lock.txt').read_text().splitlines():
        a,p=l.split();assert a==hashlib.sha256((H/p).read_bytes()).hexdigest()
    if run('discovery'):run('audit')
