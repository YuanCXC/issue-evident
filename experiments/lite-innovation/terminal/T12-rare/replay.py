"""Reproduce leave-one-repository-out conditional retrieval from sealed numeric features only."""
import os
for k in ('MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS'):os.environ[k]='1'
from base import *
import numpy as np
from scipy.optimize import minimize
import zlib,base64
def matrix(R):
 parts=[];n=sum(v['n']for v in R);assert n==119738
 for j in range(8):
  b=base64.b64decode(b''.join(Path('matrix%d.z64'%j).read_bytes().split()),validate=True)
  z=zlib.decompressobj();raw=z.decompress(b,n*7+1);assert z.eof and not z.unused_data and len(raw)==n*7
  parts.append(np.frombuffer(raw,np.uint8).reshape(n,7))
 M=np.hstack(parts).astype(np.float64)/100
 assert M.min()>=0 and M.max()<=1
 return np.split(M,np.cumsum([v['n']for v in R])[:-1])
def fit(arr):
 sizes=np.array([len(x)for x,t in arr]);b=np.cumsum(sizes)-sizes
 X=np.concatenate([x for x,t in arr])
 target=np.stack([x[t].mean(axis=0)for x,t in arr]).sum(axis=0)
 def obj(w):
  u=X@w;v=np.maximum.reduceat(u,b);a=np.exp(u-np.repeat(v,sizes));z=np.add.reduceat(a,b)
  e=(v+np.log(z)).sum()-target@w+.5*w@w
  grad=X.T@(a/np.repeat(z,sizes))-target+w
  return e,grad
 r=minimize(obj,np.zeros(X.shape[1]),jac=True,method='L-BFGS-B',options=dict(maxiter=150,ftol=1e-12,gtol=1e-7))
 assert r.success and np.isfinite(r.x).all();return r.x
def run(R,M):
 bm=list(range(14));pr=list(range(14,20));sc=list(range(28,34));cl=list(range(34,42))
 arms=dict(full=bm+pr+sc+cl,minus=bm+pr+sc,rank_anchor=bm+list(range(14,28)),shuffle=bm+pr+list(range(42,56)),prior=bm+pr,without_lex=[0,9,10,11,12,13]+pr+sc+cl,expanded=bm+pr+sc+cl)
 labels=Path('labels.jsonl').read_text().splitlines()
 A=[r['ref'].copy()for r in R];folds=[]
 for g in sorted({r['repo']for r in R}):
  test=[j for j,r in enumerate(R)if r['repo']==g]
  for k,cols in arms.items():
   train=[j for j,r in enumerate(R)if r['repo']!=g and (k=='expanded'or not r['audit'])]
   assert not set(train)&set(test)
   train_matrix=[];pos=0
   for j in train:
    l=json.loads(labels[j]);assert l['iid']==R[j]['iid'];n=len(R[j]['pos'])
    active=[t-n for t in l['gold']if t>=n]
    if active:
     train_matrix.append((M[j][:,cols],active));pos+=len(active)
   w=fit(train_matrix)
   folds.append(dict(repo=g,arm=k,ntrain=len(train),positive_questions=len(train_matrix),positive_functions=pos,ntest=len(test)))
   for j in test:A[j][k]=len(R[j]['pos'])+int(np.argmax(np.round(M[j][:,cols]@w,7)))
 seal('folds.json',dump(folds)+'\n')
 return [act(y,a)for y,a in zip(R,A)]
def commit(Z):
 forks=[z for z in Z if z['picks']['full']!=z['picks']['minus']]
 assert len(Z)==len({z['iid']for z in Z})==263 and sum(z['audit']for z in Z)==86 and sum(z['transfer']for z in Z)==141
 print('direct forks',len(forks),'in',len({z['repo']for z in forks}),'repositories')
 seal('prediction.jsonl',''.join(dump(z)+'\n'for z in Z))
 print('predictions:',sha('prediction.jsonl'))
 fs=['PLAN.md','observe.py','base.py','replay.py','input.jsonl','prediction.jsonl','labels.jsonl','folds.json']+['matrix%d.z64'%j for j in range(8)]
 seal('freeze.json',dump({k:sha(k)for k in fs})+'\n')
 assert len(forks)>=6 and len({z['repo']for z in forks})>=2
def apply():
 R=rows('input.jsonl');M=matrix(R);commit(run(R,M))
if __name__=='__main__':apply()
