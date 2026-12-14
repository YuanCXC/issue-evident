"""Policy sees only current intervals and previously paid, revealed hit counts."""
import os
for k in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):os.environ[k]='1'
import numpy as np
from scipy.optimize import linprog
from collections import defaultdict
STRATEGIES=('joint','direct','half','v1','boundary','width','single','spread','fixed')
def incidence(masks):return np.array([[(m>>j)&1 for j in range(5)]for m in masks],dtype=int)
def space(items):
 obs=np.zeros(5,dtype=int);q=defaultdict(list)
 for u in items:
  obs+=incidence([u['mask']])[0]*u['lo']
  d=u['hi']-u['lo']
  if d and u['mask']!=31:q[u['mask'],d].append(u['key'])
 return obs,dict(sorted((k,sorted(t,reverse=True))for k,t in q.items()))
def bounds(obs,M,size,delta):
 h=M.T@(M*(size*delta)[:,None])
 L=obs[:,None]-obs[None,:]+h-np.diag(h)[None,:]
 alive=np.flatnonzero(np.max(L,axis=0)<=0)
 assert len(alive)>0
 return L,alive
def done(L,alive):return not np.any(L[np.ix_(alive,alive)])
def solve(G,n,target):
 z=linprog(np.ones(len(n)),A_ub=-G.T,b_ub=-target,bounds=np.c_[np.zeros(len(n)),n],method='highs-ds',options={'threads':1})
 assert z.success and np.min(z.x@G-target)>-1.e-5,z.message
 return z.x,G@(-z.ineqlin.marginals)
def choose(kind,L,alive,obs,M,width,n,keys,p):
 if kind=='half':p=.5
 possible=obs+p*((n*width)@M)
 c=max(alive,key=lambda j:(round(possible[j],10),-int(j)))
 rivals=[j for j in alive if j!=c and (L[c,j]!=0 or L[j,c]!=0)]
 assert rivals
 diff=M[:,c,None]-M[:,rivals]
 mask=np.any(diff!=0,axis=1)
 assert mask.any()
 G=width[:,None]*np.where(diff>0,p,np.where(diff<0,1-p,0.))
 need=1-L[c,rivals];target=np.minimum(need,n@G)
 assert min(target)>0
 score=[[]for _ in range(len(n))]
 def add(v):
  for j,x in enumerate(v):score[j].append(-round(float(x),10))
 if kind in ('joint','half'):
  selection,dual=solve(G,n,target);mask=mask&(selection>1.e-7)
  assert mask.any()
  add(dual)
 if kind in ('joint','half','direct','v1','single'):
  z=G/(need if kind=='v1'else target)
  if kind=='single':add(z.max(axis=1))
  else:add(z.sum(axis=1))
  add(G.sum(axis=1))
 elif kind in ('boundary','spread','width'):
  A=M[:,alive]
  span=-L[np.ix_(alive,alive)]-L[np.ix_(alive,alive)].T
  split0=np.abs(A[:,:,None]-A[:,None,:])
  if kind=='boundary':
   # Pairs with smallest positive unresolved width receive priority.
   add(-np.min(np.where(split0,span,10**9),axis=(1,2)))
  if kind=='width':
   add(np.sum(split0/np.maximum(1,span),axis=(1,2))*width)
  add(split0.sum(axis=(1,2))*width)
 elif kind!='fixed':raise ValueError(kind)
 return min(np.flatnonzero(mask),key=lambda j:(score[j],keys[j]))
def schedule(items,kind,reveal):
 obs,Q=space(items);history=[];yes=mass=0
 if not Q:return list(np.flatnonzero(obs==obs.max()).astype(int).tolist()),history
 M=incidence([s[0]for s in Q]);width=np.array([s[1]for s in Q]);U=list(Q.values())
 n=np.array(list(map(len,U)));lookup={v['key']:v for v in items}
 while True:
  L,alive=bounds(obs,M,n,width)
  if done(L,alive):return alive.tolist(),history
  ids=np.flatnonzero((n>0)&(np.ptp(M[:,alive],axis=1)>0))
  j=choose(kind,L,alive,obs,M[ids],width[ids],n[ids],[U[z][-1]for z in ids],(1+yes)/(2+mass))
  k=int(ids[j]);x=U[k].pop();n[k]-=1
  y=reveal(x)-lookup[x]['lo'];assert 0<=y<=width[k]
  obs+=y*M[k];history.append(x);yes+=y;mass+=width[k]
