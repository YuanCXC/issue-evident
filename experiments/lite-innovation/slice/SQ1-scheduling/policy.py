"""Pure online policy. Only exposes tokens, arrival ranks and completed service feedback."""
from collections import Counter
from math import sqrt
ARMS=('SQ1','FIFO','token','SPT','fair_token','fair_SPT','no_slow','reverse','periodic','lag3')
BOUND=set(ARMS)-{'FIFO','token','SPT'}
def slow(v):
 return len(v)>=3 and sum(v[-3:])>=2
class Queue:
 def __init__(self,tokens,arm):
  assert arm in ARMS and all(type(x)==int and x>0 for x in tokens)
  self.x=tuple(tokens);self.arm=arm
  self.n=len(tokens);self.D=(self.n+3)//4
  self.ready=set(range(self.n));self.k=0
  self.multipliers=tuple(sqrt(x)for x in self.x)
  self.bins=tuple(x.bit_length()-1 for x in self.x)
  self.price=Counter();self.count=Counter();self.total=0.0
  self.innovations=[];self.pending=None
 def forecast(self,j):
  if not self.k:return self.multipliers[j]
  b=self.bins[j]
  return self.multipliers[j]*(self.price[b]+3*self.total/self.k)/(self.count[b]+3)
 def issue(self):
  assert self.pending is None and self.ready
  k,D=self.k,self.D;first=min(self.ready)
  use_bound=self.arm in BOUND
  pool=self.ready;urgent=False
  if use_bound:
   assert first>=k-D
   urgent=(first==k-D)
   pool={first} if urgent else {j for j in self.ready if j<=k+D}
  # Candidate rankings at exactly the same state, before any new feedback.
  short=min(pool,key=lambda j:(self.forecast(j),self.x[j],j))
  aged=min(pool,key=lambda j:(self.forecast(j)/(1+max(0,k-j)/D),self.x[j],j))
  signal=slow(self.innovations)
  if self.arm=='FIFO':j=first
  elif self.arm in ('token','fair_token'):j=min(pool,key=lambda i:(self.x[i],i))
  elif self.arm in ('SPT','fair_SPT'):j=short
  elif self.arm=='no_slow':j=aged
  elif self.arm=='SQ1':j=short if signal else aged
  elif self.arm=='reverse':j=aged if signal else short
  elif self.arm=='periodic':j=short if k%2==0 else aged
  elif self.arm=='lag3':j=short if slow(self.innovations[:-3])else aged
  else:raise AssertionError
  assert not use_bound or abs(j-k)<=D
  self.pending=(j,self.forecast(j))
  self.ready.remove(j)
  return j,(int(signal),int(urgent),aged,short)
 def complete(self,elapsed_us):
  assert type(elapsed_us)==int and elapsed_us>0 and self.pending is not None
  j,fore=self.pending;self.pending=None
  if self.k:self.innovations.append(int(elapsed_us>fore))
  unit=elapsed_us/self.multipliers[j];b=self.bins[j]
  self.total+=unit;self.price[b]+=unit;self.count[b]+=1;self.k+=1
  assert self.k==self.n-len(self.ready)
