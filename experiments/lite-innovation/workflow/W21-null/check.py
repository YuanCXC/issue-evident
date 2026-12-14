"""Separate count-based check for the second inspection opportunity and its assignment."""
from pathlib import Path
import json,collections,hashlib
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
X,Y,O,F,R=[json.loads((H/('discovery-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','offers','feedback','results')]
pending=[]
for i,(x,(n,m),(group,t,choices),y) in enumerate(zip(X,Y,O,F)):
    assert all(q!=t for q,p in choices.values())
    before=list(range(10))+sorted(range(10,len(x[0])),key=lambda j:-len(x[3][j]))[:3]
    if not any(m>>k&1 for k in before) and t not in y:pending.append(i)
assert len(pending)==55 and sum(bool(F[i]) for i in pending)==24
possible=[i for i in pending if any(q in F[i] for q,p in O[i][2].values())]
assert len(possible)==1
i=possible[0];assert Y[i][0]==len(F[i])==2 and Y[i][1]==0
assert {a for a,(q,p) in O[i][2].items() if q in F[i]}=={'full','no_state'}
quota=collections.Counter(O[k][0] for k in pending[:42])
assert dict(quota)=={int(k):v for k,v in R['allocation']['quota'].items()}
for name,counts in R['results'].items():
    key={'second_fixed':'second','anonymous':'full'}.get(name,name)
    candidates=[j for j in pending if O[j][0]==O[i][0]]
    if name not in ('second_fixed','anonymous'):candidates.sort(key=lambda j:-O[j][2][key][1])
    score=int(candidates.index(i)<quota[O[i][0]] and O[i][2][key][0] in F[i])
    assert counts['hits_second']==score and counts['hits']==139+score
print('pending=55, wide=24, reachable among suggestions=1, targets on that issue=2, recovered=1')

