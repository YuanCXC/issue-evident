"""Exact minimum certificate (post-hoc only) for the pre-existing W10 decisions."""
import json,itertools,sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.optimize import Bounds,LinearConstraint,milp
def certificate(rows):
 events={}; pred=[];conditions=[];terms=[]
 for old in range(2,6):
  pair=[]
  for unique in [False,True]:
   lo=hi=obs=0; upcoef=defaultdict(int);dncoef=defaultdict(int)
   for r in rows:
    a,b=r[old],r[old+1]
    if a[0]==b[0]:continue
    for sign,c,d in [(-1,a,b),(1,b,a)]:
     q,w,g,y,t=c; assert g.bit_count()<=10 and w-g.bit_count()>=10 and not y&~g
     assert q not in events or events[q]==t
     events[q]=t
     m=g&~d[2] if unique else g
     low,high=sorted([0,sign*m.bit_count()])
     truth=sign*(y&m).bit_count()
     lo+=low; hi+=high; obs+=truth
     upcoef[q]+=truth-low;dncoef[q]+=high-truth
   pair.append((obs,1-lo,upcoef,hi,dncoef))
  pred.append([z[0] for z in pair])
  if all(z[0]>0 for z in pair):
   conditions.append([[(z[1],z[2]) for z in pair]])
  else:
   conditions.append([[(z[3],z[4])] for z in pair if z[0]<=0])
 keys=sorted(events); costs=np.array([events[k] for k in keys])
 out=[]
 for parts in itertools.product(*conditions):
  req=list(itertools.chain.from_iterable(parts))
  A=np.array([[v.get(k,0) for k in keys] for b,v in req])
  b=np.array([b for b,v in req])
  def solve(c):
   res=milp(c=c,integrality=np.ones(len(keys)),bounds=Bounds(0,1),constraints=LinearConstraint(A,b,np.inf),options={'mip_rel_gap':0.0})
   assert res.success and res.mip_gap<1e-9
   x=np.rint(res.x).astype(int)
   assert np.all(A@x>=b) and min(x)>=0 and max(x)<=1
   return (int(x.sum()),int(costs@x))
  out.append(solve(np.ones(len(keys))*(costs.sum()+1)+costs))
 return dict(relevant=len(keys),actual=pred,options=out,minimum=min(out))
if __name__=='__main__':
 rows=list(map(json.loads,open(sys.argv[1]))); assert len(rows)==299
 print(json.dumps(dict(all=certificate(rows),out28=certificate([r for r in rows if r[0]]))))

