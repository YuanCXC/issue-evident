"""Independent chronological check of where a second intervention could matter."""
from pathlib import Path
import json,hashlib,collections
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase,num,spots in [('discovery',42,[9,20]),('audit',8,[24,29])]:
    X,Y,O,F,R=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','offers','feedback','results')]
    pending=[];first=0
    for i,(x,(n,m),(group,t,choices),y) in enumerate(zip(X,Y,O,F)):
        assert all(q!=t and p==0 for q,p in choices.values())
        before=list(range(10))+sorted(range(10,len(x[0])),key=lambda j:-len(x[3][j]))[:3]
        if any(m>>k&1 for k in before):continue
        if t in y:first+=1
        else:pending.append(i)
    possible=[a+1 for a,i in enumerate(pending) if any(q in F[i] for q,p in O[i][2].values())]
    assert possible==spots and len(pending)+first==R['allocation']['first']
    assert R['allocation']['second']==num
    assert len(R['results'])==43
    for name,s in R['results'].items():
        correct=sum(O[j][2][name][0] in F[j] for j in pending[:num])
        changed=sum(O[j][2][name][0]!=O[j][2]['real'][0] for j in pending[:num])
        assert s['hits_second']==correct and s['hits']==(139 if phase=='discovery' else 62)+correct
        assert s['different_second_on_shared']==changed
    score=R['results']['real']['hits']
    hist=collections.Counter(v['hits'] for k,v in R['results'].items() if k.startswith('swap'))
    assert sum(hist.values())==32 and sum(n for k,n in hist.items() if k>=score)==R['swap_ge']
    print(phase,'reachable indices',possible,'checked prefix',num,'random controls',dict(hist))

