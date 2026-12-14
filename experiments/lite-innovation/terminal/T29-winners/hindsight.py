"""Hindsight integer cover. Never used in online reveal choice."""
from design import *
from scipy.optimize import milp,Bounds,LinearConstraint
from collections import Counter
def minimum(items,truth,winners):
 obs,Q=space(items)
 if not Q:return 0
 M=incidence([m for m,d in Q]);n=np.array(list(map(len,Q.values())));d=np.array([d for m,d in Q])
 L,alive=bounds(obs,M,n,d);c=winners[0];res=np.array([0 if k in winners else 1 for k in range(5)])-L[c]
 required=[];offers=defaultdict(list)
 for x in items:
  if x['hi']==x['lo']or x['mask']==31:continue
  a=incidence([x['mask']])[0];key=x['key'];t=truth[key]
  y=(a[c]!=a)*((t-x['lo'])if a[c]else(x['hi']-t))
  if np.any(a[c]!=a[winners]):required.append(key);res-=y
  elif y.any():offers[tuple(y)].append(key)
 if res.max()>0:
  A=np.asarray(list(offers),float).T;cnt=list(map(len,offers.values()))
  sol=milp(np.ones(len(cnt)),integrality=np.ones(len(cnt)),bounds=Bounds(np.zeros(len(cnt)),cnt),constraints=LinearConstraint(A,res,np.inf),options={'mip_rel_gap':0,'threads':1})
  assert sol.success and abs(sol.fun-round(sol.fun))<1.e-7
  for xs,x in zip(offers.values(),np.rint(sol.x).astype(int)):required.extend(xs[:x])
 # Check strict elimination of every loser and universal equality of all retained winners.
 known=set(required);unknown=[dict(x,lo=truth[x['key']],hi=truth[x['key']])if x['key']in known else x for x in items]
 obs,Q=space(unknown)
 if Q:
  L,alive=bounds(obs,incidence([m for m,t in Q]),np.array(list(map(len,Q.values()))),np.array([t for m,t in Q]))
  assert done(L,alive)and alive.tolist()==winners
 else:assert np.flatnonzero(obs==obs.max()).tolist()==winners
 return len(known)
