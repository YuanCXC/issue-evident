"""Independent count check for the fixed secondary slate, with no scheduler import."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
X,Y,O,F,R=[json.loads((H/('discovery-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','offers','feedback','results')]
pending=[]
for i,(x,(n,m),(group,t,choices),y) in enumerate(zip(X,Y,O,F)):
    assert all(q!=t and p==0 for q,p in choices.values())
    before=list(range(10))+sorted(range(10,len(x[0])),key=lambda j:-len(x[3][j]))[:3]
    if not any(m>>k&1 for k in before) and t not in y:pending.append(i)
assert len(pending)==55 and sum(bool(F[i]) for i in pending)==24
possible=[i for i in pending if any(q in F[i] for q,p in O[i][2].values())]
assert len(possible)==1
i=possible[0];assert i in pending[:42]
assert Y[i][0]==len(F[i])==2 and Y[i][1]==0
assert {a for a,(q,p) in O[i][2].items() if q in F[i]}=={'full','no_null'}
assert O[i][2]['full']==O[i][2]['no_null']
for name,s in R['results'].items():
    correct=sum(O[j][2][name][0] in F[j] for j in pending[:42])
    changed=sum(O[j][2][name][0]!=O[j][2]['full'][0] for j in pending[:42])
    assert s['hits_second']==correct and s['hits']==139+correct and s['different_second_on_shared']==changed
print('same 42 assignments, one reachable issue with two targets, one same target recovered by both true-anchor methods')

