"""Audit selected indices against the original 045/112 projections before ranking."""
from source import *
def check(R,phase):
 cohort=load(R/'retrieval'/'cross.jl');pool=load(R/'retrieval'/'pool.jl')
 f=next((R/'spool'/'runs').glob('s1-file-selection/045*/20261119-file-window-coverage/rows.jsonl'))
 b=f.read_bytes()
 rec=json.loads((R/'retrieval'/'lineage.json').read_text())
 assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==rec['inputs'][f.relative_to(R/'spool').as_posix()]
 raw={x['iid']:x['files'] for x in map(json.loads,b.splitlines()) if x['iid'] in cohort and pool[x['iid']]['split']==phase}
 J=[]
 for x in data(R,phase):
  i=x['iid'];F=x['rank']
  assert F==pool[i]['files']==raw[i] and len(F)==len(set(F))
  for arm in ('main','loro'):
   for k,v in cohort[i][arm].items():assert len(v)==len(set(F[j] for j in v))==10 and all(0<=j<len(F) for j in v)
  J.append([sha(i.encode()),sha(compact(F).encode()),x['commit'],x['blob'],x['archive'],cohort[i]['main']['fields+P5']])
 assert len(raw)==len(J)
 print(compact(dict(phase=phase,n=len(J),identity=sha(compact(J).encode()))))
if __name__=='__main__':check(Path(sys.argv[1]),sys.argv[2])
