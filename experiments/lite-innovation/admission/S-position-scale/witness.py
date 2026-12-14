"""Post-score diagnostic only. Show which source positions supplied the observed nearest control hits."""
from policy import *
d=Data();g=readmap(Path('results/S_scored.jsonl'))
for r in readmap(Path('results/S.jsonl')).values():
 if not g[r['iid']]['S']['gain']['full']:continue
 x=Context(d,r['iid']);k=tuple(r['methods']['S']['arms']['full']['key'])
 loc=lambda z:min(x.lib[x.rank[z]]['source_lines'])
 dist,index=min((abs(loc(t)-loc(k)),i+1) for i,t in enumerate(x.base[:10]) if t[0]==k[0])
 print(x.iid,'nearest_anchor',index,'distance',dist)
