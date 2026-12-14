"""Separately validate frozen M6/M7 decisions and count evidence support before matched activation."""
from pathlib import Path
import sys,json,hashlib
def read(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def verify(m,R):
 f=Path('decisions.jl');d=hashlib.sha256(f.read_bytes()).hexdigest()
 summary=json.load(open(m+'-summary.json'));assert d==summary['lock']['pred_sha256']
 X=read(f);Y=read(R/'truth.jl');rank=read(R/'pool.jl');extra=read(R/'imports.jl')
 assert len(X)==263 and X.keys()==read(R/'cross.jl').keys()
 hits={};sup={}
 for i,row in X.items():
  orig=rank[i]['files'][:10]+extra[i]['extra'];assert len(set(orig))==len(orig)==15
  y=Y[i]['file'];t=row[m];n=t['n']
  assert n in (0,1) and n==int(t['support'][0]>0)
  hits[i]={'original':y in orig};sup[i]=t['support']
  for name,q in t['arms'].items():
   assert len(q)==n and not set(q)&set(orig)
   hits[i][name]=y in orig[:15-n] or y in q
 use={}
 for s in ('discovery','audit','all'):
  ids=[i for i in X if s=='all' or rank[i]['split']==s]
  z=summary[s];assert len(ids)==z['n']
  for name,h in z['hit15'].items():
   assert h==sum(hits[i][name] for i in ids)
   if name=='full':continue
   for a,b,j in [('full',name,'gain'),(name,'full','loss')]:
    assert z['full_vs'][name][j]==sum(hits[i][a] and not hits[i][b] for i in ids)
  use[s]={name:dict(positive_cases=sum(bool(sup[i][k]) for i in ids),supports=sum(sup[i][k] for i in ids)) for k,name in enumerate(('full','minus','alt'))}
 return use
if __name__=='__main__':print(json.dumps(verify(sys.argv[1],Path(sys.argv[2])),sort_keys=True,indent=2))
