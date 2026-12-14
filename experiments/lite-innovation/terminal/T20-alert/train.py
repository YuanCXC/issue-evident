"""Listwise competing null classes; no evaluation-label access. Test repositories are never trained here."""
import os
for key in ('MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS'):os.environ[key]='1'
from base import *
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax
from sklearn.ensemble import HistGradientBoostingClassifier
def fit(X,H,hits,reason,k):
 # k=0 conditional fit only. Otherwise sum of probabilities of k unavailable slots estimates final miss.
 n,m,d=X.shape;p=H.shape[1];Y=np.zeros((n,m+k))
 for j,t in enumerate(hits):
  if t:Y[j,t]=1/len(t)
  else:Y[j,m+(int(reason[j])if k==2 else 0)]=1
 penalty=np.ones(d+p*k);penalty[d::p]=.01
 def objective(theta):
  w=theta[:d];u=theta[d:].reshape(k,p)
  z=np.c_[X@w,H@u.T]
  s=z.max(axis=1);t=np.exp(z-s[:,None]);b=t.sum(axis=1)
  value=(s+np.log(b)).sum()-np.sum(z*Y)+.5*(theta*penalty)@theta
  g=t/b[:,None]-Y
  grad=np.r_[np.sum(X*g[:,:m,None],axis=(0,1)),(g[:,m:].T@H).ravel()]
  return value,grad+penalty*theta
 r=minimize(objective,np.zeros(len(penalty)),jac=True,method='L-BFGS-B',options=dict(maxiter=450,ftol=1.e-12))
 assert r.success,r.message
 return r.x[:d],r.x[d:].reshape(k,p)
def estimate(r,ix,train,test,tr):
 x,h=ix('D');X=x[train];H=h[train];ids=[r[j]['iid']for j in train]
 assert all(i in tr for i in ids)
 hits=[tr[i]['hits']for i in ids]
 valid=[j for j,t in enumerate(hits)if t];out=[j for j,t in enumerate(hits)if not t]
 reason=np.array([int(tr[i]['wide_present'])for i in ids])
 rnd=reason.copy()
 for a,b in zip(out,sorted(out,key=lambda j:digest(('T20:'+ids[j]).encode()))):rnd[a]=reason[b]
 assert sum(rnd[out])==sum(reason[out])
 bank=dict(full=fit(X,H,hits,reason,2),minus=fit(X,H,hits,reason,1),shuffle=fit(X,H,hits,rnd,2))
 w,_=fit(X[valid],H[valid],[hits[j]for j in valid],reason[valid],0)
 y=np.array([int(not t)for t in hits]);d=H.shape[1]
 pen=np.ones(d);pen[0]=.01
 def lr(b):
  sc=H@b
  return np.sum(np.logaddexp(0.,sc)-sc*y)+.5*b@(pen*b),H.T@(1/(1+np.exp(-sc))-y)+pen*b
 rr=minimize(lr,np.zeros(d),jac=True,method='L-BFGS-B',options=dict(maxiter=400,ftol=1.e-12));assert rr.success
 cl=HistGradientBoostingClassifier(max_iter=50,max_leaf_nodes=5,max_depth=3,min_samples_leaf=12,l2_regularization=1,max_bins=32,random_state=20,early_stopping=False).fit(H,y)
 pred={}
 for m in ['D','T14']:
  x,h=ix(m);X=x[test];H=h[test]
  v={k:softmax(np.c_[X@b,H@u.T],axis=1)[:,10:].sum(1) for k,(b,u)in bank.items()}
  p=softmax(X@w,axis=1);q=np.sort(p,axis=1)[:,-2:]
  v.update(logit=H@rr.x,tree=cl.predict_proba(H)[:,1],max_low=-q[:,1],gap_low=q[:,0]-q[:,1],
    entropy=-np.sum(p*np.log(p+1.e-15),axis=1),vote_low=-X[:,:,2:5].sum((1,2)),coverage_low=-H[:,25],cue_low=-X[:,:,9].max(axis=1))
  pred[m]=[{k:round(float(vv[z]),10)for k,vv in v.items()}for z in range(len(test))]
 return pred
def run():
 R=rows('input.jsonl');S=rows('train.jsonl');T={z['iid']:z for z in S}
 assert all(not x['audit'] for x in R if x['iid']in T)and len(T)==158
 cache={}
 for a in ('D','T14'):
  h=np.array([r[a]['H']for r in R])/100
  cache[a]=(np.array([r[a]['X']for r in R])/100,np.c_[np.ones(len(h)),h])
 Z=[dict(iid=r['iid'],repo=r['repo'],audit=r['audit'],transfer=r['transfer'])for r in R];F={}
 for g in sorted({r['repo']for r in R}):
  train=[j for j,r in enumerate(R)if r['repo']!=g and r['iid']in T]
  test=[j for j,r in enumerate(R)if r['repo']==g]
  assert not set(train)&set(test)
  F[g]=[len(train),len(test),sum(not T[R[j]['iid']]['hits']for j in train)]
  out=estimate(R,cache.__getitem__,train,test,{R[j]['iid']:T[R[j]['iid']]for j in train})
  for mode,v in out.items():
   for j,a in zip(test,v):Z[j][mode]=a
 seal('pred.jsonl',''.join(dump(a)+'\n'for a in Z));seal('folds.json',dump(F)+'\n')
 files=['PLAN.md','project.py','base.py','observe.py','input.jsonl','train.jsonl','train.py','pred.jsonl','folds.json']
 seal('freeze.json',dump({k:sha(k)for k in files})+'\n')
 print('pred seal',sha('pred.jsonl'),F)
if __name__=='__main__':run()
