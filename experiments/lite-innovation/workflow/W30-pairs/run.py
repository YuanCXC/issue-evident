"""One response, matched q and d. No target feedback is available while forming plans."""
from pathlib import Path
import json,hashlib,collections,math,itertools
import numpy as np
H=Path(__file__).resolve().parent
LEVELS=[(1,1),(1,2),(2,2),(2,4),(4,4),(5,5)]
MODES=['full','only_gain','gain_last','only_loss','no_rank','rank_only','first_near','same_last','same_order']
SUB={k:np.array(list(itertools.combinations(range(10),k)),int) for k,d in LEVELS}
def plans(x,b):
    f,l=x[:2];B=x[b];inv=B+[j for j in range(len(f)) if j not in B]
    n=len(f);assert n>=15 and len(B)==10
    rank=1/np.sqrt(np.minimum(np.arange(1,n+1),11))
    rank_matrix=rank[:10,None]*rank[None,:]
    f=np.array(f)[inv];l=np.array(l)[inv]
    gap=abs(l[:10,None]-l[None,:])
    same=f[:10,None]==f[None,:]
    space=np.where(same,1/(1+np.log1p(gap)),1/(2+math.log1p(int(l.max()))))
    def ret(q,d,a,z):
        batch=SUB[q];w=a[batch].sum(1).round(12)
        old=w[:,:10].copy()
        old[np.arange(len(old))[:,None],batch]=np.inf
        # Reverse before sorting old members to drop later ones first on a tie.
        v=9-np.argsort(old[:,::-1],kind='stable')[:,:d]
        u=10+np.argsort(-w[:,10:],kind='stable')[:,:d]
        gains=np.take_along_axis(w,u,axis=1).sum(1)
        loss=np.take_along_axis(w,v,axis=1).sum(1)
        net=int(np.argmax((gains-loss).round(10)))
        if z=='full':
            g=int(np.argmax(gains.round(10)));l0=int(np.argmin(loss.round(10)))
            def tail(r):return [j for j in range(9,-1,-1) if j not in batch[r]][:d]
            return dict(full=(batch[net],u[net],v[net]),only_gain=(batch[g],u[g],v[g]),
                gain_last=(batch[g],u[g],tail(g)),only_loss=(batch[l0],u[l0],v[l0]),
                same_last=(batch[net],u[net],tail(net)),same_order=(batch[net],list(range(10,10+d)),tail(net)))
        return {z:(batch[net],u[net],v[net])}
    for q,d in LEVELS:
        m=ret(q,d,rank_matrix*space,'full')
        m.update(ret(q,d,rank_matrix,'rank_only'));m.update(ret(q,d,space,'no_rank'))
        sj=np.where(same[:q,10:],gap[:q,10:],10**12).min(0)
        m['first_near']=(list(range(q)),np.argsort(sj,kind='stable')[:d]+10,list(range(10-d,10)))
        for mode,(J,U,V) in m.items():
            Q,I,R=([inv[k] for k in group] for group in (J,U,V))
            assert len(set(Q))==q and len(set(I))==len(set(R))==d
            assert not set(Q)&set(R) and set(Q+R)<=set(B) and not set(I)&set(B)
            yield q,d,mode,Q,I,R

def expose(B,Q,I,R,response):
    assert type(response)==bool
    picked=Q+[j for j in B if j not in Q and (not response or j not in R)]
    if response:picked+=I
    assert len(set(picked))==len(picked)==10
    return picked

def run(phase):
    X,Y=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation')]
    assert len(X)==len(Y)==dict(discovery=177,audit=86)[phase]
    # Freeze query/add/drop choices over every case before consulting any replies.
    all_plans={b:[list(plans(x,b)) for x in X] for b in (2,3)}
    digest=hashlib.sha256(json.dumps(all_plans,separators=(',',':'),sort_keys=True).encode()).hexdigest()
    output={}
    for b,name in [(3,'T14'),(2,'D')]:
        results={};baseline=collections.Counter()
        for x,(n,mask),off in zip(X,Y,all_plans[b]):
            B=x[b];truth={j for j in range(len(x[0])) if mask>>j&1};orig=set(B)&truth
            baseline.update(hits=len(orig),multi=int(len(orig)==n>=2),single=int(n==len(orig)==1))
            full={}
            for q,d,mode,Q,I,V in off:
                heard=bool(set(Q)&truth)
                picked=expose(B,Q,I,V,heard)
                got=set(picked)&truth
                if n==1:assert got==orig
                if mode=='full':full[q,d]=(set(Q),set(picked),got)
                if mode.startswith('same'):assert set(Q)==full[q,d][0]
                key='%d_%d'%(q,d)
                acc=results.setdefault(key,{}).setdefault(mode,collections.Counter())
                acc.update(yes=int(heard),hits=len(got),multi=int(n>=2 and len(got)==n),single=int(n==len(got)==1),
                    rescued=int(n>=2 and len(orig)<n==len(got)),lost=int(n>=2 and len(got)<n==len(orig)),
                    full_changed=int(set(picked)!=full[q,d][1]),full_gain=len(full[q,d][2]-got),full_loss=len(got-full[q,d][2]))
        strict=False
        for q,d in LEVELS:
            key='%d_%d'%(q,d);arms=results[key]
            if key=='2_2':
                strict=arms['full']['multi']>max([baseline['multi']]+[v['multi'] for k,v in arms.items() if k!='full']) and arms['full']['hits']>=baseline['hits']
                for k,v in arms.items():print(phase,name,k,v['hits'],v['multi'],v['rescued'],v['lost'])
            assert set(arms)==set(MODES)
            for v in arms.values():
                assert v['single']==baseline['single'] and v['multi']==baseline['multi']+v['rescued']-v['lost']
        print(phase,name,dict(baseline),'full multi by risk',[(k,v['full']['multi']) for k,v in results.items()],'strict',strict)
        output[name]=dict(baseline=baseline,by_quota=results,strict=strict)
    data=dict(n=len(X),targets=sum(n for n,m in Y),multi=sum(n>=2 for n,m in Y),budget=10*len(X),plan_digest=digest,results=output)
    (H/(phase+'-results.json')).write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
if __name__=='__main__':
    for r in (H/'lock.txt').read_text().splitlines():
        h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
    for phase in ('discovery','audit'):run(phase)

