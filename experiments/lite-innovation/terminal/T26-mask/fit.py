import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
from choose import *
import numpy as np
from scipy.special import expit
from scipy.optimize import minimize
import zlib,base64
def data():
 for s in Path('prior.sha256').read_text().splitlines():
  h,f=s.split('  ');assert sha(f)==h
 d=json.loads(Path('projection.json').read_text())
 assert sha('inputs.jsonl')==d['inputs']and sha('labels.jsonl')=='07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917'
 R=rows('inputs.jsonl');x=zlib.decompress(base64.b64decode(Path('matrix.z64').read_bytes()))
 assert digest(x)==d['raw']and len(x)==126574*47
 A=np.split(np.frombuffer(x,np.uint8).reshape(-1,47)/100,np.cumsum([r['count']for r in R])[:-1])
 return R,A
def fit(T,mode):
 sizes=np.array([len(x)for x,t in T]);b=np.cumsum(sizes)-sizes
 X=np.concatenate([x for x,t in T])
 if mode=='binary':
  target=sum(x[t].sum(axis=0)for x,t in T);n=sum(len(t)for x,t in T)
  def cost(w):
   y=X@w[:-1]+w[-1];p=expit(y)
   return np.logaddexp(0.,y).sum()-w[:-1]@target-n*w[-1]+.5*(w[:-1]@w[:-1])+.005*w[-1]**2,np.r_[X.T@p-target+w[:-1],p.sum()-n+.01*w[-1]]
  w=np.r_[np.zeros(X.shape[1]),-6.]
 else:
  target=sum(x[t].mean(axis=0)for x,t in T)
  def cost(w):
   y=X@w;u=np.maximum.reduceat(y,b)
   exp=np.exp(y-np.repeat(u,sizes));s=np.add.reduceat(exp,b)
   return (np.log(s)+u).sum()-w@target+.5*(w@w),X.T@(exp/np.repeat(s,sizes))-target+w
  w=np.zeros(X.shape[1])
 z=minimize(cost,w,jac=True,method='L-BFGS-B',options=dict(maxiter=350,ftol=1e-11));assert z.success,z.message
 return z.x[:-1]if mode=='binary'else z.x
def features(X,k):return X[:,:11]if k=='static'else np.c_[X[:,:11],X[:,11+9*k:20+9*k]]
def decision(r,v):
 pool=[j for j in range(len(v))if j not in r['D']and j not in r['T21']]
 vals=np.round(v,7);j=max(pool,key=vals.__getitem__)
 return [j,int(round(1e7*(vals[j]-vals[r['old']])))]
def run():
 R,X=data();L=Path('labels.jsonl').read_text().splitlines();out=[dict(iid=r['iid'],values={})for r in R];folds={}
 trainmodes=dict(full=0,self_visible=1,rotate=2,miss=0,static='static',binary=0)
 Y={k:[features(x,k)for x in X]for k in [0,1,2,3,'static']}
 for i,r in enumerate(R):
  A=Y[3][i]
  for p,j in [('lex',1),('start',11),('interval',12)]:
   v=A[:,j]+.001*A[:,1]if j!=1 else A[:,j]
   out[i]['values'][p]=decision(r,v)
 for repo in sorted(set(t['repo']for t in R)):
  train=[i for i,r in enumerate(R)if not r['audit']and r['repo']!=repo]
  test=[i for i,r in enumerate(R)if r['repo']==repo]
  folds[repo]=dict(train=len(train),test=len(test))
  for mode,c in trainmodes.items():
   T=[]
   for i in train:
    r=R[i];l=json.loads(L[i]);assert l['iid']==r['iid']
    z=l['gold'];x=Y[c][i]
    if mode=='miss':
     m=[j for j in range(r['count'])if j not in r['D']];z=[u for u,j in enumerate(m)if j in z];x=x[m]
    if z or mode=='binary':T.append((x,z))
   folds[repo][mode]=[len(T),sum(len(z)for x,z in T)]
   w=fit(T,mode)
   for i in test:
    v=Y['static'if mode=='static'else 3][i]@w
    out[i]['values'][mode]=decision(R[i],v)
  print(repo,folds[repo]['full'],folds[repo]['miss'],flush=True)
 seal('offers.jsonl',''.join(dump(z)+'\n'for z in out))
 seal('folds.json',dump(folds)+'\n')
 actions=resolve(R,out);seal('actions.jsonl',''.join(dump(z)+'\n'for z in actions))
 fs=['PLAN.md','base.py','observe.py','project.py','prior.sha256','projection.json','inputs.jsonl','labels.jsonl','choose.py','fit.py','offers.jsonl','folds.json','actions.jsonl']
 seal('freeze.json',dump({f:sha(f)for f in fs})+'\n');print(sha('actions.jsonl'))
if __name__=='__main__':run()
