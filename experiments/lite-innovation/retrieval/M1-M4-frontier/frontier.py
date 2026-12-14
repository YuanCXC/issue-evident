"""Post hoc reachability from locked choices only. Not a policy or a result of combining methods."""
import json,hashlib,sys
from pathlib import Path
def load(p):return {r['iid']:r for r in map(json.loads,p.read_text().splitlines())}
def masked(i):return hashlib.sha256(('Lite-M:'+i).encode()).hexdigest()[:12]
def frozen(p):
 raw=(p/'decisions.jl').read_bytes();sha=hashlib.sha256(raw).hexdigest()
 assert sha==json.loads((p/'sealed.json').read_text())['pred_sha256']
 return load(p/'decisions.jl'),sha
def compute(R,A,B):
 X,h1=frozen(A);Y,h2=frozen(B);assert set(X)==set(Y) and len(X)==263
 pool=load(R/'pool.jl');imports=load(R/'imports.jl');target=load(R/'truth.jl')
 out={'prediction_digests':[h1,h2]};arms={'M1':X,'M2':X,'M3':Y,'M4':Y}
 def block(ids):
  full={m:set() for m in arms};other={m:set() for m in arms};fail=set();remote=set()
  for i in ids:
   f=target[i]['file'];rank=pool[i]['files'];prior=rank[:10]+imports[i]['extra']
   if f in prior:continue
   fail.add(i)
   if f not in rank:remote.add(i)
   for m,source in arms.items():
    x=source[i][m];assert all(len(c)==len(set(c))==x['n'] and not set(c)&set(prior) for c in x['arms'].values())
    if f in x['arms']['full']:full[m].add(i)
    if any(f in v for k,v in x['arms'].items() if k!='full'):other[m].add(i)
  overlay={}
  for label,U in [('miss15',fail),('miss50And15',remote)]:
   F=set().union(*full.values())&U;O=set().union(*other.values())&U
   overlay[label]=dict(n=len(U),full_union=len(F),competing_union=len(O),both=len(F&O),full_only=sorted(map(masked,F-O)),controls_only=sorted(map(masked,O-F)),neither=len(U-(F|O)),full_arm_reaches={k:len(v&U) for k,v in full.items()},unique_vs_own_competitors={k:len(v&U-other[k]) for k,v in full.items()})
  overlay['n']=len(ids);overlay['prior_hits']=len(ids)-len(fail)
  return overlay
 for part in ['all','discovery','audit']:
  ids=[i for i in X if part=='all' or pool[i]['split']==part];out[part]=block(ids)
 return out
if __name__=='__main__':print(json.dumps(compute(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
