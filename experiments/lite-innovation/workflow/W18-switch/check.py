"""Static headroom diagnostic, not an additional policy."""
from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent
for r in (H/'lock.txt').read_text().splitlines():
    h,p=r.split();assert hashlib.sha256((H/p).read_bytes()).hexdigest()==h
X,Y,R=[json.loads((H/('discovery-'+k+'.json')).read_bytes()) for k in ('signal','evaluation','results')]
base=0;ranks=[]
for x,(n,mask) in zip(X,Y):
    m=len(x[0])
    assert mask >=0 and mask.bit_count()<=n and (mask>>(m+x[5]))==0
    base+=(mask & ((1<<m)-1)).bit_count()
    ranks.extend(j+1 for j in range(x[5]) if mask>>(j+m)&1)
ranks.sort()
assert ranks==[1,2,8,8,10] and base==135 and base+len(ranks)==R['pool_ceiling']
assert all(s['budget']==1770 and s['reallocated']==291 and s['max_reads']<=15 for s in R['results'].values())
upper=base+sum(j<=5 for j in ranks)
assert upper==R['results']['fixed_3']['hits']==137
print(dict(table=base,extra_ranks=ranks,at_most_five_in_order=upper))

