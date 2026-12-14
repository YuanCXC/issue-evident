"""A pooled review budget with masked, per-inspection yes/no feedback."""
import json,hashlib,heapq,collections,math
from pathlib import Path
H=Path(__file__).resolve().parent
MODES=['adaptive','linear','no_reset','from_start','fixed_ten','first_only','extra_3','extra_6']
def next_slot(x,history):
    files,_,line=x
    pos=[j for j,y in history if y];seen={j for j,y in history}
    if not pos:return len(history)
    neg=[j for j,y in history if not y]
    def cost(j,q):
        if files[j]!=files[q]:return 1,0,0,j
        lo,hi=sorted((line[j],line[q]))
        border=any(files[t]==files[j] and lo<line[t]<hi for t in neg)
        return 0,border,hi-lo,j
    return min((j for j in range(len(files)) if j not in seen),key=lambda j:min(cost(j,q) for q in pos))
def interval(mode,history):
    if mode=='fixed_ten':return 1
    hits=[j for j,(_,y) in enumerate(history) if y]
    if not hits and mode!='from_start':return 1
    r=len(history)-1-hits[-1] if hits else len(history)
    if mode=='no_reset':r=len(history)-hits[0]-len(hits)
    if mode=='linear':return r+1
    if mode=='first_only':return 10**7
    if mode.startswith('extra_'):return 1 if r<int(mode[-1]) else 10**7
    return 2**r
def execute(X,observe,mode):
    N=len(X);q=[(0,i) for i in range(N)];histories=[[] for x in X]
    for _ in range(10*N):
        due,i=heapq.heappop(q);h=histories[i];j=next_slot(X[i],h)
        assert j not in [a for a,v in h]
        hit=observe(i,j);assert type(hit)==bool
        h.append((j,hit))
        if len(h)<len(X[i][0]):heapq.heappush(q,(due+interval(mode,h),i))
    return histories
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
        hh=execute(X,lambda i,j:bool(Y[i][1]&(1<<j)),m)
        s=measure(hh,Y);assert s['budget']==10*len(X)
        if phase=='discovery' and m=='fixed_ten':assert (s['hits'],s['multi'])==(128,15) and s['equal10']==177
        report[m]=s
        print(m,s)
    ok=report['adaptive']['hits']>max(report[m]['hits'] for m in MODES[1:]) and report['adaptive']['multi']>=report['fixed_ten']['multi']
    out=dict(n=len(X),targets=sum(g for g,mask in Y),methods=report,advance=ok)
    (H/(phase+'-results.json')).write_text(json.dumps(out,indent=1)+'\n')
    return ok
if __name__=='__main__':
    for l in (H/'lock.txt').read_text().splitlines():
        a,p=l.split();assert a==hashlib.sha256((H/p).read_bytes()).hexdigest()
    if run('discovery'):run('audit')
