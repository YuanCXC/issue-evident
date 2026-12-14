import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax,expit
from data import *
def feature(r,F):
 n=r['count'];a=np.zeros((n,10));pos=np.array(r['pos'])
 assert np.all(pos[:,:2]>0)
 a[:r['n'],:7]=np.c_[1/pos[:,:2],pos[:,:2]<=10,pos[:,2],1-np.arange(r['n'])/r['n'],np.ones(r['n'])]
 a[r['D'],7:]=np.c_[np.ones(10),1/(1+np.arange(10)),1-np.arange(10)/10]
 return np.c_[F,a]
def optimize(f,w):
 p=minimize(f,w,method='L-BFGS-B',jac=True,options={'maxiter':450,'ftol':1e-11})
 assert p.success,p.message
 return p.x
def counts(H,c):
 n,d=H.shape;Y=np.eye(4)[c];p=np.ones((d,4));p[0]=.01
 def f(w):
  B=w.reshape(d,4);a=H@B;u=a.max(axis=1);z=np.exp(a-u[:,None]);s=z.sum(axis=1)
  return (np.log(s)+u).sum()-(a*Y).sum()+.5*(p*B*B).sum(),(H.T@(z/s[:,None]-Y)+p*B).ravel()
 return optimize(f,np.zeros(d*4)).reshape(d,4)
def sympoly(p,b,size):
 # e_1(p) = 1 per issue. Stable, normalized low-order elementary symmetric polynomials.
 s2=np.add.reduceat(p*p,b);s3=np.add.reduceat(p**3,b)
 e2=(1-s2)/2;e3=(1-3*s2+2*s3)/6
 e2=np.maximum(1e-22,e2);e3=np.maximum(1e-22,e3)
 return e2,e3
def cond(X,c,b,size,target):
 def fun(w):
  v=X@w;u=np.maximum.reduceat(v,b);p=np.exp(v-np.repeat(u,size));s=np.add.reduceat(p,b);p/=np.repeat(s,size)
  g2,g3=sympoly(p,b,size)
  e=c@(u+np.log(s))+np.log(g2[c==2]).sum()+np.log(g3[c==3]).sum()
  v1=np.repeat(np.where(c==1,1.,0.),size)*p
  v2=np.repeat(np.where(c==2,1/g2,0.),size)*p*(1-p)
  v3=np.repeat(np.where(c==3,1/g3,0.),size)*p*(np.repeat(g2,size)-p*(1-p))
  return e-target@w+.5*w@w,X.T@(v1+v2+v3)-target+w
 return optimize(fun,np.zeros(X.shape[1]))
def binary(X,H,c,b,size,target):
 d=X.shape[1];p=np.ones(d+H.shape[1]);p[d]=.01
 t=np.r_[target,H.T@c]
 def fun(w):
  a=X@w[:d]+np.repeat(H@w[d:],size);z=expit(a);g=np.r_[X.T@z,H.T@np.add.reduceat(z,b)]
  return np.logaddexp(0.,a).sum()-w@t+.5*(p*w)@w,g-t+p*w
 w=np.zeros(len(p));w[d]=-6.
 return optimize(fun,w)
def moments(p):
 e2,e3=sympoly(p,np.array([0]),[len(p)])
 v=np.stack([p,p*(1-p)/e2[0],p*(e2[0]-p*(1-p))/e3[0]],1)
 assert np.min(v)>-1.e-9 and np.max(v)<1+1e-9 and np.max(np.abs(v.sum(axis=0)-[1,2,3]))<1.e-6
 return v
def opt(r,s,y,post,prior,mode):
 p=softmax(s);v=moments(p);mass=float(post[1:].sum())
 # Stable order on the same conditional logits; mixture of inclusion probabilities preserves it.
 rank=np.argsort(-s,kind='stable').tolist()
 mandatory=set(r[mode])-set(r['D'])
 core=sorted(mandatory)+[t for t in rank if t in r[mode]and t not in mandatory][:8-len(mandatory)]
 assert len(set(core))==8 and mandatory<=set(core)
 extra=[t for t in rank if t not in core][:6]
 alt=[int(t)for t in np.argsort(-y,kind='stable')if t not in core][:6]
 prob=v[extra]@post[1:];assert np.all(np.diff(prob)<1e-10)
 def q(x):return np.rint(x*1e9).astype(np.int64).tolist()
 return dict(core=core,extra=extra,full=q(prob),one=q(p[extra]*mass),replace=q(p[extra]*(post@np.arange(4))),global_count=q((v[extra]@prior)*mass),conditional=q(p[extra]),alt=alt,binary=q(y[alt]),confidence=q((1-p.max())/np.arange(1,7)))
def fit(folder):
 for line in Path('first.sha256').read_text().splitlines():
  h,f=line.split('  ');assert sha(f)==h
 R=unpack('numeric.z64');L=folder/'labels.jsonl';F=folder/'matrix.z64'
 assert sha(L)=='07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917'
 assert sha(F)=='6ac701fb2e35156fe8a1b23c8ba6b7e8639ab18ffaa3274ed51f41e12bf216fd'
 lines=L.read_text().splitlines();sizes=np.array([r['count']for r in R]);assert sizes.sum()==126574
 raw=zlib.decompress(base64.b64decode(F.read_text().strip(),validate=True));assert len(raw)==20*sizes.sum()
 split=np.split(np.frombuffer(raw,np.uint8).reshape(-1,20)/100,np.cumsum(sizes)[:-1])
 X=[feature(r,t)for r,t in zip(R,split)]
 H=np.c_[np.ones(len(R)),np.array([r['h']for r in R])/100];pred=[{}for r in R];folds={}
 for repo in sorted(set(r['repo']for r in R)):
  train=[j for j,r in enumerate(R)if r['repo']!=repo and not r['audit']]
  test=[j for j,r in enumerate(R)if r['repo']==repo]
  T=[json.loads(lines[j])for j in train]
  assert all(z['iid']==R[j]['iid']for z,j in zip(T,train))
  c=np.array([len(z['gold'])for z in T]);assert c.max()<=3
  size=sizes[train];b=np.cumsum(size)-size
  Xc=np.concatenate([X[j]for j in train]);Hc=H[train]
  target=sum(X[j][z['gold']].sum(axis=0)for z,j in zip(T,train)if z['gold'])
  w=cond(Xc,c,b,size,target);u=counts(Hc,c);wb=binary(Xc,Hc,c,b,size,target)
  prior=np.bincount(c,minlength=4)[1:]/(c>0).sum()
  folds[repo]=dict(n=len(train),test=len(test),counts=np.bincount(c,minlength=4).tolist())
  for j in test:
   y=X[j];d=y.shape[1];p=softmax(H[j]@u);z=expit(y@wb[:d]+H[j]@wb[d:])
   pred[j]={k:opt(R[j],y@w,z,p,prior,k)for k in ('T21','D')}
   pred[j].update(iid=R[j]['iid'],post=np.rint(p*1.e9).astype(np.int64).tolist())
  print(repo,len(train),len(test),flush=True)
 pack('offers.z64',pred);seal('folds.json',dump(folds)+'\n')
 seal('freeze.json',dump({str(f):sha(f)for f in ['PLAN.md','data.py','first.sha256','numeric.z64','fit.py','choose.py','offers.z64','folds.json']})+'\n')
 print(sha('offers.z64'))
if __name__=='__main__':
 import sys
 fit(Path(sys.argv[1]))
