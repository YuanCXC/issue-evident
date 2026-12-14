"""Verify without importing upstream code or consulting original scorer."""
import json,sys,hashlib
from pathlib import Path
from collections import Counter
def read(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def check(m,R):
 lock=json.load(open('sealed.json'));assert hashlib.sha256(Path('decisions.jl').read_bytes()).hexdigest()==lock['digest']
 Y=read(R/'truth.jl');F=read(R/'pool.jl');G=read(R/'imports.jl');X=read('decisions.jl');O=json.load(open(m+'-summary.json'))
 assert len(X)==263 and X.keys()==read(R/'cross.jl').keys()
 output={}
 for group in ('all','discovery','audit'):
  scores=Counter();pairs=Counter();other=Counter()
  for i,r in X.items():
   if group!='all' and F[i]['split']!=group:continue
   f=Y[i]['file'];p=F[i]['files'];old=p[:10]+G[i]['extra'];t=r[m]
   support=set(t['supported']);pool=set(r['pool']);assert support<=pool and not pool&set(old)
   scores['original']+=f in old;other['supported_appearances']+=len(support);other['file_pool']+=f in pool
   other['file_pool_original50miss']+=f in pool and f not in p;other['supported']+=f in support;other['supported_original50miss']+=f in support and f not in p
   other['n']+=1;other['changed']+=bool(support);z={'original':f in old}
   for k,chosen in t['arms'].items():
    assert len(chosen)==int(bool(support)) and set(chosen)<=pool
    window=old[:-1]+chosen if support else old
    assert len(window)==len(set(window))==15
    z[k]=f in window;scores[k]+=z[k]
   for k in z:pairs[k,z['full']-z[k]]+=1
  s=O[group];assert scores==Counter(s['hits']) and s['active']==other['changed'] and other['supported']==s['pool_miss']
  for k,r in s['pairs'].items():assert pairs[k,1]==r['gain'] and pairs[k,-1]==r['loss']
  output[group]=dict(other)
 return output
if __name__=='__main__':print(json.dumps(check(sys.argv[1],Path(sys.argv[2])),sort_keys=True,indent=2))
