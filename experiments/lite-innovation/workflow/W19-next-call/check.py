"""Post-hoc reachable choices from the first negative prefix; not a new run."""
from pathlib import Path
from collections import Counter
import json,hashlib,run
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
X,Y=[json.loads((H/('discovery-'+k+'.json')).read_bytes()) for k in ('signal','evaluation')]
hh,spare=run.simulate(X,lambda i,j:bool(Y[i][1]>>j&1),'full')
out=Counter()
for x,(n,mask),h in zip(X,Y,hh):
    m=len(x[0])
    if len(h)<=13:continue
    assert not any(y for j,y in h[:13])
    out['enter']+=1;head=set(j for j,y in h[:13]);k=len(h)-13
    assert 1<=k<=2
    out['second']+=int(k>=2)
    frontier={m+j for j,r in enumerate(x[5]) if head.intersection(r[2])}
    out['direct_available']+=int(bool(frontier))
    first=h[13][0]
    for j,(near,lex,fwd,loose,bwd) in enumerate(x[5]):
        if not (mask>>(m+j)&1):continue
        out['kept_candidates']+=1
        out['direct_hits_available']+=int(bool(head.intersection(fwd)))
        out['loose_hits_available']+=int(bool(head.intersection(loose)))
        out['reverse_hits_available']+=int(bool(head.intersection(bwd)))
        out['nearest_hits_available']+=int(near<k)
        out['lexical_hits_available']+=int(lex<k)
        out['dynamic_new_available']+=int(k>=2 and not head.intersection(fwd) and first in fwd)
print(json.dumps(out,sort_keys=True))

