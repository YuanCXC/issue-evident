"""Cross-fit structural granularity predictors; each process opens other repositories only."""
import os
for k in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):os.environ[k]='1'
from io32 import *
from collections import Counter
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
MODES=['full','no_role','no_loss','mispaired','title','low_max','low_gap','T20_one','T20_two','fixed_hash']
def cuts(R):
 out={}
 for dev,k in [(1,9),(0,4)]:
  count=Counter(r['repo']for r in R if r['dev']==dev);n=sum(count.values())
  m={g:k*c//n for g,c in count.items()}
  for g in sorted(count,key=lambda g:(-(count[g]*k%n),sha(g)))[:k-sum(m.values())]:m[g]+=1
  assert sum(m.values())==k;out[dev]=m
 return out
def shuffled(R):
 # A fixed derangement within each repository and split, except singleton strata.
 d={}
 for x in {r['repo']for r in R}:
  for s in (0,1):
   a=sorted((r for r in R if r['repo']==x and r['dev']==s),key=lambda r:sha('T32-mis:'+r['id']))
   for r,t in zip(a,a[1:]+a[:1]):d[r['id']]=t['role']
 return d
def logit(X,y,Z):
 mean=X.mean(axis=0);sd=np.maximum(X.std(axis=0),.1)
 X=np.c_[np.ones(len(X)),(X-mean)/sd];Z=np.c_[np.ones(len(Z)),(Z-mean)/sd]
 reg=np.full(X.shape[1],4.);reg[0]=.001
 def fun(w):
  f=X@w
  return np.sum(np.logaddexp(0.,f)-y*f)+.5*w@(reg*w),X.T@(expit(f)-y)+reg*w
 z=minimize(fun,np.zeros(X.shape[1]),method='L-BFGS-B',jac=True,options={'maxiter':300,'ftol':1.e-12,'gtol':1.e-8})
 assert z.success
 return Z@z.x
def predict(R,repo,root):
 learn=[r for r in R if r['dev']and not r['protect']and r['repo']!=repo]
 test=[r for r in R if r['repo']==repo]
 labels={}
 for name in sorted({q['repo']for q in learn}):
  assert name!=repo and re.fullmatch('[a-zA-Z0-9_-]+',name)
  block=get(root/(name+'.json'));assert set(block)=={r['id']for r in R if r['dev']and r['repo']==name}
  labels.update(block)
 assert all(q['id']not in labels for q in test)
 y,h=np.array([labels[r['id']]for r in learn]).T
 remap=shuffled(R)
 out={r['id']:{}for r in test}
 for mode in ('full','no_role','mispaired'):
  def vec(r):return r['generic']+({'full':r['role'],'no_role':[],'mispaired':remap[r['id']]}[mode])
  X=np.array([vec(r)for r in learn]);Z=np.array([vec(r)for r in test])
  help_score=logit(X,y,Z);lost=logit(X,h,Z)
  for r,a,b in zip(test,help_score,lost):
   q=out[r['id']];q[mode]=round(float(a-b),9)
   if mode=='full':q['no_loss']=round(float(a),9)
 for r in test:
  p=out[r['id']];g=r['generic']
  p['title']=g[0]-g[1];p['fixed_hash']=0
  p.update(zip(('low_max','low_gap','T20_one','T20_two'),r['confidence']))
 decisions={i:[]for i in out};quota=cuts(R)
 for dev in (1,0):
  cap=quota[dev].get(repo,0);pool=[r['id']for r in test if r['dev']==dev and not r['protect']]
  assert cap<=len(pool)
  for mode in MODES:
   for i in sorted(pool,key=lambda i:(-out[i][mode],sha('T32:'+i)))[:cap]:decisions[i].append(mode)
 return dict(n_train=len(learn),scores=out,actions=decisions)
def run(root,out):
 import subprocess,sys
 R=get('observed.b64');out.mkdir(exist_ok=True)
 names=sorted({r['repo']for r in R});assert len(names)==12
 for name in names:subprocess.run([sys.executable,'-B','policy.py',str(root),str(out),name],check=True)
 seal('sealed.sha256',''.join(sha((out/(s+'.json')).read_bytes())+'  '+str(out/(s+'.json'))+'\n'for s in names).encode())
 allacts={k:a for name in names for k,a in get(out/(name+'.json'))['actions'].items()}
 assert len(allacts)==263
 for flag,k in ((1,9),(0,4)):assert all(sum(m in allacts[r['id']]for r in R if r['dev']==flag)==k for m in MODES)
 print('budgets verified:',cuts(R))
if __name__=='__main__':
 import sys
 verify('freeze.sha256')
 if len(sys.argv)==3:run(Path(sys.argv[1]),Path(sys.argv[2]))
 else:
  repo=sys.argv[3]
  store(str(Path(sys.argv[2])/(repo+'.json')),predict(get('observed.b64'),repo,Path(sys.argv[1])))
