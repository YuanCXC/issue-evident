"""Freeze two legal donor seats, not a decision to intervene in any particular task."""
import os
for k in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):os.environ[k]='1'
from io33 import *
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax
def fit(X,hits):
 # Exactly T20's conditional k=0 L2 model, restricted to original-hit development rows outside the test repo.
 y=np.zeros(X.shape[:2])
 for j,h in enumerate(hits):y[j,h]=1/len(h)
 def obj(w):
  z=X@w;s=z.max(axis=1);t=np.exp(z-s[:,None]);b=t.sum(axis=1)
  loss=(s+np.log(b)).sum()-np.sum(z*y)+.5*w@w
  g=t/b[:,None]-y
  return loss,np.sum(X*g[:,:,None],axis=(0,1))+w
 a=minimize(obj,np.zeros(X.shape[2]),jac=True,method='L-BFGS-B',options=dict(maxiter=450,ftol=1.e-12))
 assert a.success
 return a.x
def fold(R,g,train):
 approved={}
 for h in sorted({r['repo']for r in R}-{g}):
  assert re.fullmatch('[a-zA-Z0-9_-]+',h)
  x=get(train/(h+'.json'))
  assert set(x)<={r['id']for r in R if r['repo']==h and r['dev']}
  approved.update(x)
 t=[r for r in R if approved.get(r['id'])];u=[r for r in R if r['repo']==g]
 assert not(set(r['id']for r in u)&set(approved))
 X=lambda rows:np.array([r['X']for r in rows])/100
 w=fit(X(t),[approved[r['id']]for r in t]);z=softmax(X(u)@w,axis=1);out={}
 for r,p in zip(u,z):
  assert abs(p.max()+r['ref'])<=1.e-9
  d=r['p'];J=[j for j,k in enumerate(d)if k in d[:j]]
  assert len(J)==len(r['new'])
  assert all(set(d[:j]+d[j+1:])==set(d)for j in J)
  drop=max(J)if J else None
  low=min(J,key=lambda j:(round(float(p[j]),10),-j))if J else None
  out[r['id']]=dict(eligible=J,duplicate=drop,low=low)
 return dict(train=len(t),seats=out)
def run(src,where):
 import subprocess,sys
 where.mkdir(exist_ok=True);R=get('pool.b64')
 names=sorted({r['repo']for r in R})
 for g in names:subprocess.run([sys.executable,'-B','controls.py',str(src),str(where),g],check=True)
 seal('sealed.sha256',''.join(sha((where/(g+'.json')).read_bytes())+'  '+str(where/(g+'.json'))+'\n'for g in names).encode())
 print('All original T20 held-out confidence maxima reproduced; donor slots frozen.')
if __name__=='__main__':
 import sys
 verify('freeze.sha256')
 src,where=map(Path,sys.argv[1:3])
 if len(sys.argv)==4:store(str(where/(sys.argv[3]+'.json')),fold(get('pool.b64'),sys.argv[3],src))
 else:run(src,where)
