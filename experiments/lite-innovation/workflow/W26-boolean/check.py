"""Independent check of response costs and action masks for all boolean policies."""
import json,hashlib,run
from pathlib import Path
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase in ['discovery','audit']:
    X,Y,O,F,R=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','offers','feedback','results')]
    for mode,stat in R['results'].items():
        queries=[run.query(x,mode) for x in X];replies=[];cost=0
        for i,q in enumerate(queries):
            cost+=len(q)
            assert set(q)<=set(range(10)) and len(q)==len(set(q))
            if mode=='full':
                group={X[i][0][j] for j in q}
                assert len(group)==1 and q==[j for j in range(10) if X[i][0][j] in group]
            replies.append(any(Y[i][1]&2**j for j in q))
        orders,_=run.choose(X,O,queries,replies,mode)
        assert stat['queries']==sum(bool(q) for q in queries)
        assert cost==stat['before'] and sum(replies)==stat['positive']
        hits=total=0
        for i,row in enumerate(orders):
            n=len(X[i][0]);m=Y[i][1]
            assert len(set(row))==len(row) and row[:len(queries[i])]==queries[i]
            total+=len(row)
            reviewed=sum(2**j for j in row if j<n)
            hits+=(reviewed&m).bit_count()+len({j-n for j in row if j>=n}&set(F[i]))
        assert hits==stat['hits'] and total==len(X)*10==cost+stat['after']
    print(phase,len(R['results']),'strategies verified, full costs',R['results']['full']['before'],R['results']['full']['after'])

