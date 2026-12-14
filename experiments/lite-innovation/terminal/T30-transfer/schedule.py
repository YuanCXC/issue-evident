"""Offline reviewer only. No hidden label outcomes or timing metadata in this module."""
from anchor.design import np,incidence,bounds,done
from collections import defaultdict
KINDS=('full','position','ordinal','display','ordinal_pair','identity_pair','naive','additive','other_repo','t29')
def cells(s):return (0,1+s//2,3+s%2,5+s)
def pairs(s,y,t):return (9+y,11+(s//2+2*y)*2+t//2,19+(s+4*y)*4+t)
class Review:
 def __init__(self,rows,P):
  Q=sorted((u['key'],u['mask'],u['hi'],r['repo'],r['iid'])for r in rows for u in r['groups']if u['hi']>0 and u['mask']!=31)
  self.keys=[u[0]for u in Q];assert len(set(self.keys))==len(self.keys)
  self.width=np.array([u[2] for u in Q],int);self.M=incidence([u[1]for u in Q]).reshape((-1,5))
  rid={};fam={};self.members=[];m=[];features=[]
  for k,(h,_,w,r,i) in enumerate(Q):
   assert len(P[h])==w==len(set(t for t,s in P[h]))
   self.members.append([])
   for t,s in P[h]:
    assert 0<=s<4
    self.members[-1].append(len(m));m.append(k)
    features.append((rid.setdefault(r,len(rid)),fam.setdefault((i,t),len(fam)),s))
  self.g=np.asarray(m,int);self.r,self.f,self.s=np.array(features,int).reshape((-1,3)).T
  # Last index is the running total. Peer predictions subtract the complete current repository.
  self.count=np.zeros((len(rid)+1,51,2),int)
  self.memo=np.zeros((len(fam),8),int);self.paid=set()
 def pay(self,k,observed):
  assert k not in self.paid and len(observed)==self.width[k]
  self.paid.add(k)
  for q,bit in zip(self.members[k],observed):
   r=int(self.r[q]);t=int(self.s[q]);siblings=self.memo[self.f[q]];assert bit in (0,1)
   for B in (self.count[-1],self.count[r]):
    for cell in cells(t):B[cell,bit]+=1
    for z,n in enumerate(siblings):
     if n:
      s=z%4;y=z//4
      for cell in pairs(s,y,t):B[cell,bit]+=n
      for cell in pairs(t,bit,s):B[cell,y]+=n
   siblings[4*bit+t]+=1
 def expected(self,kind):
  if kind=='t29':
   neg,pos=self.count[-1,0];return self.width*((pos+1)/(neg+pos+2))
  peer=self.count[-1]-self.count[:-1]
  def sm(idx,base):
   r=self.r if np.ndim(idx)<2 else self.r[:,None]
   obs=peer[r,idx]
   return (obs[...,1]+2*base)/(obs[...,0]+obs[...,1]+2)
  a=self.s//2;b=self.s%2
  prior=sm(0,.5);original=sm(1+a,prior);p=sm(5+self.s,original)
  if kind=='other_repo':p=prior
  elif kind=='ordinal':p=original
  elif kind=='display':p=sm(3+b,prior)
  elif kind!='position':
   d=self.memo[self.f];n=d.sum(axis=1)
   if kind in ('naive','additive'):
    p=(d[:,4:].sum(axis=1)+(1 if kind=='naive'else 2*p))/(n+2)
   else:
    z=np.arange(8)[None,:];y=z//4;s=z%4
    if kind=='identity_pair':idx=9+y;p=prior
    elif kind=='ordinal_pair':idx=11+(s//2+2*y)*2+a[:,None];p=original
    elif kind=='full':idx=19+(s+4*y)*4+self.s[:,None]
    else:raise ValueError(kind)
    estimate=sm(idx,p[:,None])
    p=np.where(n>0,(d*estimate).sum(axis=1)/np.maximum(n,1),p)
  assert np.all((p>0)&(p<1))
  return np.bincount(self.g,weights=p,minlength=len(self.keys))
 def schedule(self,kind,show):
  M=self.M;w=self.width;n=np.ones(len(M),int);obs=np.zeros(5,int);history=[]
  while True:
   L,alive=bounds(obs,M,n,w)
   if done(L,alive):return alive.tolist(),history
   ids=np.flatnonzero(n&(np.ptp(M[:,alive],axis=1)>0))
   y=self.expected(kind)[ids];A=M[ids]
   possible=obs+y@A
   c=max(alive,key=lambda j:(round(possible[j],10),-int(j)))
   rivals=[j for j in alive if j!=c and (L[c,j]!=0 or L[j,c]!=0)]
   d=A[:,c,None]-A[:,rivals]
   G=np.where(d>0,y[:,None],np.where(d<0,(w[ids]-y)[:,None],0.))
   target=np.minimum(1-L[c,rivals],G.sum(axis=0))
   assert target.min()>0
   value=np.round((G/target).sum(axis=1),10);gain=np.round(G.sum(axis=1),10)
   # keys were sorted before the run, so the first tie is the lowest hash.
   best=np.flatnonzero(value==value.max());idx=best[np.argmax(gain[best])]
   k=int(ids[idx]);assert gain[idx]>0
   key=self.keys[k];bits=show(key);self.pay(k,bits)
   n[k]=0;obs+=sum(bits)*M[k];history.append(key)
