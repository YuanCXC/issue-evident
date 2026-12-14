"""One matching scalar per arm and fold; held-out labels are not fit inputs."""
import os
for k in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','BLIS_NUM_THREADS'):os.environ[k]='1'
import numpy as np
import scipy.optimize as opt
from replay import *
def rk(v):return [1/v,1/math.sqrt(v),float(v<=3),float(v==1),1.] if v else [0.]*5
def prior(R,I):
 p=R/'retrieval'
 a,b,c=[load(p/fn) for fn in ['pool.jl','fields.jl','source.jl']]
 X={}
 for i in I:
  n=len(a[i]['files']);rows=[]
  for j,(obs,t) in enumerate(zip(a[i]['obs'],c[i]['x']),1):
   u,v=obs[0][:2]
   rows.append(rk(j)+rk(u)+rk(v)+t[0]+t[1]+t[2])
  X[i]=np.column_stack([np.asarray(rows,dtype=np.float64),b[i]['x']]);assert len(X[i])==n
 return X
def base_fit(indices,X,L):
 train=[i for i in indices if L[i]>=0]
 y=[L[i] for i in train];n,m=len(y),X[train[0]].shape[1]
 Z=np.zeros((n,50,m));mask=np.full((n,50),-1e10)
 for j,i in enumerate(train):Z[j,:len(X[i])]=X[i];mask[j,:len(X[i])]=0
 Y=Z[np.arange(n),y].sum(0);F=Z.reshape(-1,m);del Z
 def loss(w):
  z=(F@w).reshape(n,50)+mask
  v=z.max(1);es=np.exp(z-v[:,None]);den=es.sum(1)
  return (np.log(den)+v).sum()-Y@w+0.5*w@w,(es/den[:,None]).ravel()@F-Y+w
 ans=opt.minimize(loss,np.zeros(m),jac=True,method='L-BFGS-B',options={'ftol':1e-10,'maxiter':300})
 assert ans.success;return ans.x
def fit_scalar(grid,votes,L):
 idx=[i for i in grid if i in L and L[i]>=0 and votes[i]['active']]
 methods=list(next(iter(votes.values()))['vote']);c=len(methods);n=len(idx)
 if not n:return {k:0. for k in methods}
 y=np.asarray([L[i] for i in idx])
 base=np.full((n,50),-1e10);H=np.zeros((c,n,50))
 for j,i in enumerate(idx):
  v=len(grid[i]);base[j,:v]=grid[i]
  for h,m in enumerate(methods):H[h,j,:v]=np.log1p(votes[i]['vote'][m])
 response=H[:,np.arange(n),y].sum(axis=1)
 # Derivative is strictly increasing. Fixed bracketing by maximal centered gradient.
 extent=H.max(axis=2).sum(axis=1)+1;a=-extent;b=extent
 for step in range(60):
  w=(a+b)/2;V=base[None]+H*w[:,None,None];e=np.exp(V-V.max(axis=2,keepdims=True))
  grad=w+((H*e).sum(axis=2)/e.sum(axis=2)).sum(axis=1)-response
  a=np.where(grad<=0,w,a);b=np.where(grad>0,w,b)
 return {m:round(float(q),10) for m,q in zip(methods,(a+b)/2)}
def group(i):return i.split('__')[0]
def fold(i):return int(sha(('file-fold-v1:'+i).encode()),16)%5
def extract(p):
 feats={}
 for f in sorted(Path('../private/').glob('fixture-'+p+'-*.local')):
  z=json.loads(f.read_text());assert not z.keys()&feats.keys();feats.update(z)
 return feats
def fit(R,p):
 cohort=load(R/'retrieval'/'cross.jl')
 split={q:[r['iid'] for r in data(R,q)] for q in (['discovery'] if p=='discovery' else ['discovery','audit'])}
 train=split['discovery'];evals=split[p];V={i:r for q in split for i,r in extract(q).items()}
 assert set(V)==set(train+evals)
 X=prior(R,V)
 # Discovery labels are used for fitting only; each tested fold and repository is absent from its own fit.
 L=dict(zip(train,label_projection(R,'discovery',train)));groups=[]
 if p=='discovery':
  for f in range(5):groups.append(('main','fold'+str(f),[i for i in train if fold(i)!=f],[i for i in evals if fold(i)==f]))
 else:groups.append(('main','dev-all',train,evals))
 for g in sorted({group(i) for i in evals}):
  groups.append(('loro','out-'+safealias(g),[i for i in train if group(i)!=g],[i for i in evals if group(i)==g]))
 params={};records={i:{k:v for k,v in V[i].items() if k!='vote'} for i in evals}
 for i,v in records.items():
  v['repo']=safealias(group(i));v['vote']={m:[[j,x] for j,x in enumerate(a) if x] for m,a in V[i]['vote'].items()} if v['active'] else {}
 for k,tag,tr,te in groups:
  assert not set(tr)&set(te) and all(i in train for i in tr)
  if k=='loro':assert not {group(i) for i in tr}&{group(i) for i in te}
  w=base_fit(tr,X,L);params[tag]=dict(weight=fit_scalar({i:X[i]@w for i in tr},V,L),n=len(tr),fit=sum(L[i]>=0 for i in tr),used=sum(L[i]>=0 and V[i]['active'] for i in tr),fold_sha=rowhash([tr,te]),prior_sha=rowhash(w.round(10).tolist()))
  for i in te:
   assert k not in records[i];s=X[i]@w;first=np.argsort(-s,kind='stable')[:10].tolist()
   assert first==cohort[i][k]['fields+P5']
   records[i][k]=dict(fold=tag,first=first,logits=s.round(9).tolist() if V[i]['active'] else [])
 rows=[records[i] for i in evals];seal=lock(rows,params)
 for name,z in zip(('rows','params','seal'),(rows,params,seal)):save_or_check(p+'.'+name+'.json',z,False)
 print(seal)
if __name__=='__main__':fit(Path(sys.argv[1]),sys.argv[2])
