"""Freeze one-slot outside candidates for all 263 cases without labels."""
from pathlib import Path
import hashlib,json,sys
from bridge import read,extract,cache
from pairs import make
def decide(docs,tests,slot,original):
 def ranks(pairs):
  out={}
  for j,row in enumerate(pairs,1):
   if row[slot]:out.setdefault(row[slot],j)
  return out
 a,b=ranks(docs),ranks(tests);joint=(set(a)&set(b))-set(original)
 rank=sorted(joint,key=lambda p:(max(a[p],b[p]),a[p]+b[p],p))
 return {'chosen':rank[0] if rank else None,'joint':rank,'doc':list(a),'test':list(b)}
def predict(src,packets,n,k):
 cases=read(Path(src)/'cases.jl');out=Path('candidate-'+str(k)+'.jl');done=read(out) if out.exists() else {}
 assert len(cases)==263
 for j,i in enumerate(sorted(cases)):
  if j%int(n)!=int(k) or i in done:continue
  r={t:cases[i][t] for t in ('iid','rank','commit','snapshot_id')}
  assert i==r['iid']
  if len(cache)>33000:cache.clear()
  archive=Path(src)/(i+'.tgz');packet=Path(packets)/(i+'.json.gz')
  d=extract(r,archive,packet);t=make(r,archive,packet)
  assert len(d)<=24 and len(t)<=24
  x=dict(iid=i,doc_count=len(d),test_count=len(t),chain=decide(d,t,0,r['rank']),lex=decide(d,t,1,r['rank']))
  with out.open('a') as f:f.write(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n')
  print(i,len(d),len(t),flush=True)
if __name__=='__main__':predict(*sys.argv[1:])
