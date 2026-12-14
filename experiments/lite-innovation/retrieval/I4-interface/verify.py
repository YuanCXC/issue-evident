"""Cross-check the feasibility boundary with membership from actual first-library identities."""
import json,gzip,hashlib,sys
from collections import Counter
from pathlib import Path
def read(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def h(b):return hashlib.sha256(b).hexdigest()
def run(R,P,Y):
 X=read('decisions.jl');gold=read(Y);parts=read(R/'pool.jl');out=json.load(open('I4-summary.json'));seal=out['lock']
 assert h(Path('decisions.jl').read_bytes())==seal['digest'] and X.keys()==read(R/'cross.jl').keys() and len(X)==263
 levels=list(seal['levels']);t={n:Counter() for n in ('all','audit','discovery')};sizes=Counter();n=Counter()
 for i,r in X.items():
  pkt=json.load(gzip.open(P/(i+'.json.gz')))
  identities={tuple(x['key']) for x in pkt['library'][:len(pkt['bound'])]}
  assert len(identities)==len(pkt['bound'])
  v=gold[i]['targets'];check={h(json.dumps(k,separators=(',',':')).encode()) for k in v if tuple(k) not in identities}
  a=r['available'];z=dict(n=1,targets=len(v),original=len(v)-len(check),missing=len(check))
  for name in levels:
   keys=set(a[name]);sizes[name]+=len(keys);n[name]+=bool(keys);z[name]=len(check&keys);z[name+'_cases']=int(bool(z[name]))
  for group in ('all',parts[i]['split']):t[group].update(z)
 for k in levels:assert sizes[k]==seal['levels'][k]['keys'] and n[k]==seal['levels'][k]['cases']
 assert all(dict(c)==out['counts'][g] for g,c in t.items())
 return {k:dict(v) for k,v in t.items()}
if __name__=='__main__':print(json.dumps(run(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
