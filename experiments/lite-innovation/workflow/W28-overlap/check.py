"""Replay single-bit flips and paired full-completion changes."""
import json,hashlib,run
from pathlib import Path
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase in ['discovery','audit']:
    X,Y,R=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','results')]
    for b,key in [(2,'D'),(3,'T14')]:
        rescued=lost=at_risk=0
        for x,(n,m) in zip(X,Y):
            q,B,A=run.pair(x,b,'full')
            assert set(q)==set(B)&set(A)
            true={j for j in range(len(x[0])) if m>>j&1}
            response=bool(set(q)&true)
            current=run.choose(q,B,A,response,'full')
            flip=run.choose(q,B,A,not response,'full')
            assert len(current)==len(set(current))==10
            h0=len(set(B)&true);h1=len(set(current)&true)
            if n==1:
                assert h0==h1
                at_risk+=int(h1==1 and not response and not set(flip)&true)
            if n>=2:
                rescued+=int(h0<n==h1);lost+=int(h1<n==h0)
        group=R['results'][key]
        assert [rescued,lost,at_risk]==[group[k] for k in ('rescue','loss','single_at_risk_if_false_positive')]
        print(phase,key,rescued,lost,at_risk)

