"""U4. Load the sibling U1 experiment's compact projection. Never run repository code."""
import os
for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','BLIS_NUM_THREADS']:os.environ[k]='1'
from pathlib import Path
import hashlib, math, json, sys
import numpy as np, scipy.optimize as so
def sha(x):return hashlib.sha256(x).hexdigest()
def keyed(i):return sha(('consistency-2026:'+i).encode())[:12]
def table(p):return {keyed(x['iid']):x for x in map(json.loads,open(p))}
def get(p):return json.loads(p.read_bytes())
def write(p,z):
 raw=(json.dumps(z,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
 print(p,sha(raw),flush=True)
def rk(k):return [1/k,1/math.sqrt(k),int(k<=3),int(k==1),1] if k else [0,0,0,0,0]
def design(row,pool):
 H=np.array([r['prior']+r['fields']+r['role']+r['lex']+r['loo'] for r in row['data']],dtype=float)
 A=np.array([[rk(q[0][k]) for q in pool['obs']] for k in range(1,9)],dtype=float)
 assert np.array_equal(H[:,10:15],A[0])
 return np.delete(H,slice(10,15),axis=1),A
def fit(Z,tr,y,obj):
 # Factor out the bulk of the common features to avoid duplicating static measurements.
 ids=[i for i in tr if y[i]>=0];n=len(ids);m=Z[ids[0]][0].shape[1]
 t=5 if obj in ('U4','Aug','Std') else 1
 X=np.zeros([n,50,m]);A=np.zeros([n,t,50,5]);M=np.full([n,50],-1.e10)
 for k,i in enumerate(ids):
  h,a=Z[i];X[k,:len(h)]=h;M[k,:len(h)]=0.
  if obj!='Blind':A[k,:,:len(h)]=a[:t]
 X=X.reshape(-1,m);A=A.reshape(-1,5)
 j=np.arange(n);p=[y[i] for i in ids]
 def loss(w):
  H=((X@w[:m]).reshape(n,50)+M)[:,None,:]+(A@w[m:]).reshape(n,t,50)
  q=H.max(2);exp=np.exp(H-q[:,:,None]);den=exp.sum(2)
  ce=np.log(den)+q-H[j,:,p]
  if obj in ('U4','Std'):
   s=1. if obj=='U4' else -1.
   r=s*ce;a=r.max(1);v=np.exp(r-a[:,None]);beta=v/v.sum(1)[:,None]
   f=s*(np.log(v.mean(1))+a).sum()
  else:
   f=ce.mean(1).sum();beta=np.full_like(ce,1/t)
  g=exp/den[:,:,None];g[j,:,p]-=1.;g*=beta[:,:,None]
  return (f+.5*(w@w),np.r_[g.sum(1).ravel()@X,g.ravel()@A]+w)
 ans=so.minimize(loss,np.zeros(m+5),jac=True,method='L-BFGS-B',options={'ftol':1.e-10,'maxiter':300})
 assert ans.success
 return ans.x
def run(root,part):
 assert part in ('dev','check')
 u=Path('U-'+part+'.json');lock=get(u.with_suffix('.lock'));assert sha(u.read_bytes())==lock['pred']
 proj=get(u);baseline=proj['rows']
 rows={}
 for name,h in proj['inputs'].items():
  f=Path(name)
  assert f.name==name and sha(f.read_bytes())==h
  for x in map(json.loads,open(f)):
   assert x['id'] not in rows
   rows[x['id']]=x
 assert len(rows)==(177 if part=='dev' else 263)
 for name,h in proj['pins'].items():assert sha((root/name).read_bytes())==h
 prior=table(root/'cross.jl');pool=table(root/'pool.jl');learn=table(root/'learn.jl')
 D=[i for i in prior if i in learn];T=[i for i in prior if i in baseline]
 assert len(D)==177 and set(D)<=set(rows) and len(T)==(177 if part=='dev' else 86)
 y={i:pool[i]['files'].index(learn[i]['file']) if learn[i]['file'] in pool[i]['files'] else -1 for i in D}
 data={i:design(rows[i],pool[i]) for i in rows}
 if part=='dev':
  folds=[('main',[i for i in D if rows[i]['fold']!=f],[i for i in D if rows[i]['fold']==f]) for f in range(5)]
 else:folds=[('main',D,T)]
 for r in sorted({rows[i]['repo'] for i in T}):
  folds.append(('loro',[i for i in D if rows[i]['repo']!=r],[i for i in T if rows[i]['repo']==r]))
 out={i:{'main':{},'loro':{}} for i in T}
 for name in ('Clean','Blind','Aug','Std','U4'):
  for mode,tr,te in folds:
   assert not set(tr)&set(te) and set(tr)<=set(D)
   if mode=='loro':assert not {rows[i]['repo'] for i in tr}&{rows[i]['repo'] for i in te}
   w=fit(data,tr,y,name)
   for i in te:
    z,a=data[i];scr=(z@w[:-5])[None,:]+a@w[-5:]
    ranks=np.argsort(-scr,kind='stable')[:,:10].tolist()
    assert len(ranks)==8 and all(len(set(q))==10 for q in ranks)
    if name=='Clean':assert ranks[0]==baseline[i][mode]['loo'],(mode,i)
    if name=='Blind':assert all(q==ranks[0] for q in ranks)
    assert name not in out[i][mode]
    out[i][mode][name]=ranks
  print(name,part,flush=True)
 p=Path('U4-'+part+'.json');write(p,dict(rows=out,base=lock['pred']))
 write(p.with_suffix('.lock'),{'pred':sha(p.read_bytes())})
if __name__=='__main__':
 assert not sys.flags.optimize
 run(Path(sys.argv[1]),sys.argv[2])
