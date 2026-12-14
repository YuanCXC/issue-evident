import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
from rank import *
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax
def fit(X,y):
 target=sum(x[t].mean(axis=0)for x,t in zip(X,y))
 def f(w):
  v=X@w;u=v.max(axis=1);p=np.exp(v-u[:,None]);s=p.sum(axis=1)
  return (u+np.log(s)).sum()-target@w+.5*w@w,(X*(p/s[:,None])[:,:,None]).sum(axis=(0,1))-target+w
 z=minimize(f,np.zeros(X.shape[2]),jac=True,method='L-BFGS-B',options={'maxiter':240,'ftol':1e-12});assert z.success
 return z.x
def train():
 R=data();assert sha('labels.jsonl')=='07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917'
 lines=Path('labels.jsonl').read_text().splitlines()
 P=[None]*len(R)
 for repo in sorted(set(t['repo']for t in R)):
  train=[];Ys=[]
  for j,r in enumerate(R):
   if r['repo']==repo or r['audit']:continue
   t=json.loads(lines[j]);assert t['iid']==r['iid']
   pos=[k for k,v in enumerate(r['D'])if v in t['gold']]
   if pos:train.append(r['D_x']);Ys.append(pos)
  w=fit(np.asarray(train)/100,Ys)
  for j,r in enumerate(R):
   if r['repo']!=repo:continue
   pr=softmax((np.array(r['T21_x'])/100)@w)
   P[j]=dict(iid=r['iid'],train=len(train),p=np.maximum(1,np.rint(1e9*pr)).astype(np.int64).tolist())
 seal('pred.jsonl',''.join(dump(v)+'\n'for v in P))
 print(sha('pred.jsonl'))
if __name__=='__main__':train()
