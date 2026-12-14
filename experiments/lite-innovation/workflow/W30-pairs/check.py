"""Enumerate all hypothetical two-function truths on each plan's B union I.
Any item outside this union is absent in both views, so cannot change completion.
"""
from pathlib import Path
import json,itertools,hashlib,collections,run
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
for phase in ('discovery','audit'):
    X=json.loads((H/(phase+'-signal.json')).read_bytes())
    for b in (2,3):
        checked=0
        for x in X:
            B=set(x[b])
            for q,d,mode,Q,I,V in run.plans(x,b):
                # Derive the two observed slates rather than assuming signed counts.
                no=set(run.expose(x[b],Q,I,V,False));yes=set(run.expose(x[b],Q,I,V,True))
                queries=set(Q);win=loss=0
                for a,c in itertools.combinations(B|set(I),2):
                    picked=yes if a in queries or c in queries else no
                    before=a in B and c in B;after=a in picked and c in picked
                    win+=int(after and not before);loss+=int(before and not after);checked+=1
                assert win==loss==q*d
        print(phase,b,'pair plans checked',checked)

