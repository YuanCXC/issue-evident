"""Second arithmetic route: score only eligible key replacement deltas."""
import sys,json,hashlib,gzip
from collections import Counter
from pathlib import Path
def read(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def sha(b):return hashlib.sha256(b).hexdigest()
def mask(k):return sha(json.dumps(k,separators=(',',':')).encode())
def verify(m,R,P,G):
 X=read('decisions.jl');Y=read(G);M=read(R/'pool.jl');Z=json.load(open(m+'-summary.json'))
 assert sha(Path('decisions.jl').read_bytes())==Z['lock']['digest'] and X.keys()==read(R/'cross.jl').keys() and len(X)==263
 results={};rows={}
 for i,x in X.items():
  pkt=json.load(gzip.open(P/(i+'.json.gz')));L=pkt['library'];B=set(map(tuple,pkt['bound']))
  gold=set(map(tuple,Y[i]['targets']));init=sum(key in B for key in gold);q=x[m];s=x['donor'];a=q['arms']
  row={'original':init};stats=Counter(targets=len(gold),cases=1,active=int(bool(q['fit'])),raw=sum(mask(k) in q['raw'] for k in gold),fitting=sum(mask(k) in q['fit'] for k in gold))
  for b,v in a.items():
   row[b]=init
   if v is None:assert not q['fit'];continue
   old=L[s['slot']];key=tuple(v['key']);assert old['key']==s['key']==pkt['bound'][s['bound_slot']]
   assert old['id']==v['id'] and len(old['source_lines'])>=len(v['source_lines']) and old['tokens']>=v['tokens'] and key not in B
   if b=='full':assert mask(key) in q['fit']
   row[b]+=int(key in gold)-int(tuple(old['key']) in gold)
  rows[i]=row,stats
 for group in ('all','discovery','audit'):
  totals=Counter();counts=Counter();wins=Counter();losses=Counter()
  for i,(r,c) in rows.items():
   if group!='all' and M[i]['split']!=group:continue
   totals.update(r);counts.update(c)
   for k in r:wins[k]+=r['full']>r[k];losses[k]+=r['full']<r[k]
  z=Z[group];assert totals==z['hits'] and counts['cases']==z['n']
  for k in ('targets','active','raw','fitting'):assert counts[k]==z[k]
  for k in totals:assert wins[k]==len(z['pairs'][k]['wins']) and losses[k]==len(z['pairs'][k]['losses'])
  results[group]=dict(hits=dict(totals),counts=dict(counts),wins=dict(wins),losses=dict(losses))
 return results
if __name__=='__main__':print(json.dumps(verify(sys.argv[1],*map(Path,sys.argv[2:])),sort_keys=True,indent=2))
