"""Small masked cases: compare interval tests and offline minimum to full enumeration."""
from design import *
from hindsight import minimum
import random,itertools,warnings
warnings.filterwarnings('ignore',message='Unrecognized options detected.*')
def run():
 rng=random.Random(1139);n=0
 for case in range(35):
  groups=[dict(key=str(k),mask=rng.randint(1,30),lo=0,hi=rng.randint(1,2))for k in range(5)]
  truth={v['key']:rng.randint(0,v['hi'])for v in groups}
  def leaders(y):
   votes=np.asarray(y)@incidence([r['mask']for r in groups])
   return tuple(np.flatnonzero(votes==votes.max()))
  W=list(leaders(list(truth.values())))
  opt=5
  for mask in range(32):
   dom=[(truth[v['key']],)if mask>>j&1 else range(v['hi']+1)for j,v in enumerate(groups)]
   allw={leaders(z)for z in itertools.product(*dom)}
   q=[dict(v,hi=truth[v['key']],lo=truth[v['key']])if mask>>j&1 else v for j,v in enumerate(groups)]
   obs,Q=space(q)
   if Q:
    L,s=bounds(obs,incidence([k[0]for k in Q]),np.array(list(map(len,Q.values()))),np.array([k[1]for k in Q]))
    assert done(L,s)==(len(allw)==1)
    if done(L,s):assert tuple(s)in allw
   if len(allw)==1:opt=min(opt,mask.bit_count())
   n+=1
  assert minimum(groups,truth,W)==opt
  for kind in STRATEGIES:
   pred,H=schedule(groups,kind,truth.__getitem__)
   assert pred==W and len(H)>=opt
 print('enumerated states',n)
if __name__=='__main__':run()
