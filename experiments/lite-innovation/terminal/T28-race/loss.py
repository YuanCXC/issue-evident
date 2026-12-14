"""Analytic expected physical line cost under exponential races; no Monte Carlo."""
import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import numpy as np,itertools,math
from scipy.optimize import minimize
def cap(inc,d=10):return np.array([sum(n for m,n in inc if m&(1<<i))for i in range(d)],float)
def build(examples,kind):
 X=[];C=[];idx=[];P=[];Q=[];a=[]
 for j,(x,t,v)in enumerate(examples):
  d=len(x);c=cap(v,d);assert np.all(c>0);X.append(x);C.append(c)
  if kind=='additive':v=[(1<<i,u)for i,u in enumerate(c)]
  elif kind=='steps':v=[(1<<i,1)for i in range(d)]
  A=[[w]for w in t]if kind=='single'and t else[t];den=sum(n for _,n in v)*len(A)
  for s in A:
   mask=sum(1<<int(k)for k in s)
   for m,n in v:
    idx.append(j);P.append([int(bool(m&(1<<k)))for k in range(d)])
    Q.append([int(bool((m|mask)&(1<<k)))for k in range(d)]);a.append(n/den)
 return np.array(X),np.log(C),np.array(idx),np.array(P,float),np.array(Q,float),np.array(a)
def loss(w,b):
 X,lncost,idx,P,Q,a=b
 v=X@w-lncost;u=np.exp(v-v.max(axis=1)[:,None]);select=u[idx]
 top=np.sum(select*P,axis=1);den=np.sum(select*Q,axis=1)
 p=top/den
 g=select*(P-Q*p[:,None])*(a/den)[:,None]
 z=np.zeros_like(u);np.add.at(z,idx,g)
 return a@p,np.einsum('ij,ijk->k',z,X)
def learn(w0,data):
 def f(w):
  a,g=loss(w,data);d=w-w0
  return a+.5*d@d,g+d
 z=minimize(f,w0,method='L-BFGS-B',jac=True,options={'maxiter':180,'ftol':1e-12})
 assert z.success
 return z.x
def exact(w,x,t,v):
 d=len(x);c=cap(v,d)
 u=np.exp(x@w)/c;tot=0.;cw=sum(n for m,n in v)
 for order in itertools.permutations(range(d)):
  prob=1.;mask=0;hit=False
  for i,j in enumerate(order):
   prob*=u[j]/sum(u[k]for k in order[i:])
   if not hit:
    mask|=1<<j;hit=j in t
  tot+=prob*sum(n for m,n in v if m&mask)/cw
 return tot
def test():
 rnd=np.random.default_rng(6628);worst=grad=0.;nmask=0
 for d in (3,4,5):
  v=[(u,int(rnd.integers(1,15)))for u in range(1,1<<d)]
  x=rnd.normal(size=(d,4));w=rnd.normal(size=4)
  for m in range(1<<d):
   t=[j for j in range(d)if m&(1<<j)]
   f=build([(x,t,v)],'full');y,g=loss(w,f)
   y0=exact(w,x,t,v);worst=max(worst,abs(y0-y));nmask+=1
   for q in np.eye(len(w)):
    a=loss(w+q*1e-5,f)[0];b=loss(w-q*1e-5,f)[0]
    grad=max(grad,abs((a-b)/2e-5-q@g))
 assert worst<1e-12 and grad<1e-8
 print('enumerated target sets',nmask,'max_abs_error',worst,'gradient_error',grad)
if __name__=='__main__':test()
