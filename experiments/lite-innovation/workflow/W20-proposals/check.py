"""Reconstruct the common all-negative entry set and all 90 fixed pair controls."""
import json,hashlib,itertools,collections
from pathlib import Path
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
X,Y,R=[json.loads((H/('discovery-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','results')]
entry=[];inside=0;outside=0
for i,(x,(n,m)) in enumerate(zip(X,Y)):
    width=len(x[0]);inside+=(m&((1<<width)-1)).bit_count()
    if m&1023:continue
    next3=sorted(range(10,width),key=lambda k:(-len(x[3][k]),k))[:3]
    if any(m>>k&1 for k in next3):continue
    entry.append(i)
    outside+=sum(m>>k&1 for k in set(x[5]))
assert len(entry)==R['pool_eligible']==59 and inside==135 and outside==R['outside_possible']==4
D=R['results'];scores=[]
for first,second in itertools.permutations(range(10),2):
    hits=0;extra=42
    for i in entry:
        sources=X[i][5]
        plan=list(dict.fromkeys([sources[first],sources[second],*sources]))
        if Y[i][1]>>plan[0]&1:hits+=1
        elif extra and len(plan)>1:
            extra-=1;hits+=Y[i][1]>>plan[1]&1
    got=D['%d_%d'%(first,second)]
    assert not extra and got['off_table_hits']==hits and got['hits']==inside+hits
    scores.append(got['hits'])
assert all(v['budget']==1770 and v['reallocated']==291 and v['off_table_reads']==101 and v['off_table_issues']==59 and v['multi']==15 and not v['fallback'] for v in D.values())
print(dict(inside=inside,reachable_extra=outside,scores=dict(sorted(collections.Counter(scores).items()))))
print('first nominations', [sum(Y[i][1]>>X[i][5][k]&1 for i in entry) for k in range(10)])

