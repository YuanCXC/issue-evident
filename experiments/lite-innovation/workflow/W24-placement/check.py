"""Independently recompute placement-only tail mass via enumerating small success sets."""
from pathlib import Path
from fractions import Fraction
import itertools,math,collections,json,hashlib
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase in ['discovery','audit']:
    X,Y,O,F,R=[json.loads((H/(phase+'-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','offers','feedback','results')]
    miss10=[i for i,(n,m) in enumerate(Y) if not m&1023]
    miss13=[i for i in miss10 if not any(Y[i][1]>>j&1 for j in sorted(range(10,len(X[i][0])),key=lambda j:-len(X[i][3][j]))[:3])]
    cap=collections.Counter(O[i][0] for i in miss13)
    assert len(miss13)==R['remaining_outside']
    for source,idx in [('position_anchor',1),('nearest',2)]:
        a=R['outcomes'][source];win={i for i,t in enumerate(O) if t[idx] in F[i]}
        assert a['results']['all13']['nominated_hits']==len(win.intersection(miss13))
        order10=[i for g,n in cap.items() for i in [j for j in miss10 if O[j][0]==g][:n]]
        assert a['results']['only10']['nominated_hits']==len(win.intersection(order10))
        for key,ids in [('all',list(range(len(X)))),('after_ten',miss10)]:
            by=collections.Counter(O[i][0] for i in ids)
            opportunities=sorted(win.intersection(ids))
            hits=collections.defaultdict(Fraction)
            for pattern in itertools.product([0,1],repeat=len(opportunities)):
                yes=collections.Counter(O[i][0] for i,y in zip(opportunities,pattern) if y)
                no=collections.Counter(O[i][0] for i,y in zip(opportunities,pattern) if not y)
                probability=Fraction(1)
                for g in set(yes)|set(no):
                    probability*=Fraction(math.perm(cap[g],yes[g])*math.perm(by[g]-cap[g],no[g]),math.perm(by[g],yes[g]+no[g]))
                hits[sum(pattern)]+=probability
            assert sum(hits.values())==1
            expected=sum(p for n,p in hits.items() if n>=len(win.intersection(miss13)))
            assert expected==Fraction(a['assignment'][key]['fraction'])
            print(phase,source,key,float(expected))

