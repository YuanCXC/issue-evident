"""Local fits from the same discovery labels only. No access to test labels."""
import os
for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','BLIS_NUM_THREADS']:os.environ[k]='1'
import sys, json, math, hashlib
from pathlib import Path
import numpy as np, scipy.optimize as so
def sha(x):return hashlib.sha256(x).hexdigest()
def keyed(i):return sha(('consistency-2026:'+i).encode())[:12]
def table(p):return {keyed(x['iid']):x for x in map(json.loads,open(p))}
def load(p):return {x['id']:x for x in map(json.loads,open(p))}
def dump(x):return json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False)
def write(p,z):
 raw=(dump(z)+'\n').encode()
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
 print(p,sha(raw),flush=True)
def fit(X,tr,y):
 idx=[i for i in tr if y[i]>=0];n=len(idx);m=X[idx[0]].shape[1]
 H=np.zeros([n,50,m]);V=np.full([n,50],-1.e10)
 for j,i in enumerate(idx):
  H[j,:len(X[i])]=X[i];V[j,:len(X[i])]=0.
 positive=H[np.arange(n),[y[i] for i in idx]].sum(0)
 F=H.reshape(-1,m)
 def loss(w):
  a=(F@w).reshape(n,50)+V
  z=a.max(1);e=np.exp(a-z[:,None]);d=e.sum(1)
  return ((np.log(d)+z).sum()-positive@w+.5*w@w,(e/d[:,None]).ravel()@F-positive+w)
 ans=so.minimize(loss,np.zeros(m),jac=True,method='L-BFGS-B',options={'ftol':1.e-10,'maxiter':300})
 assert ans.success
 return ans.x
B='prior fields role';L=B+' lex'
A=L+' bag adj';C=L+' pairs cross uniq'
BASE={'P5minus':'prior','P5':'prior role','fields':'prior fields','fields+P5':'prior role fields'}
ARMS={**BASE,'L':L,'U1':L+' mask','sham':L+' sham','loo':L+' loo',
      'adj':A,'U2':A+' seq','reverse':A+' rev','shuffle':A+' rot',
      'marginal':C,'U3':C+' proof','placebo':C+' placebo'}
PAIR={'U1':['L','sham','loo'],'U2':['adj','reverse','shuffle'],'U3':['marginal','placebo']}
def read_data(part):
 rows={};shas={}
 for path in sorted(Path.cwd().glob('features-*.jl')):
  if part=='dev' and '-check-' in path.name:continue
  ex=load(path);assert not set(ex)&set(rows)
  rows.update(ex);shas[path.name]=sha(path.read_bytes())
 assert len(rows)==(177 if part=='dev' else 263)
 return rows,shas
def train(root,part,arms,tag='U'):
 assert part in ('dev','check')
 rows,shas=read_data(part)
 prior=table(root/'cross.jl');pool=table(root/'pool.jl');learn=table(root/'learn.jl')
 assert len(prior)==263 and set(rows)<=set(prior)
 ids=[i for i in prior if i in rows]
 D=[i for i in ids if rows[i]['part']=='dev'];T=[i for i in ids if rows[i]['part']==part]
 assert len(D)==177 and set(D)==(set(prior)&set(learn))
 y={i:pool[i]['files'].index(learn[i]['file']) if learn[i]['file'] in pool[i]['files'] else -1 for i in D}
 # Match archive order; training labels never used for testing a row in the same fold.
 if part=='dev':
  folds=[('main',[i for i in D if rows[i]['fold']!=f],[i for i in D if rows[i]['fold']==f]) for f in range(5)]
 else:folds=[('main',D,T)]
 for repo in sorted({rows[i]['repo'] for i in T}):
  folds.append(('loro',[i for i in D if rows[i]['repo']!=repo],[i for i in T if rows[i]['repo']==repo]))
 out={i:dict(repo=rows[i]['repo'],width=rows[i]['width'],source=rows[i]['source'],txt_changed=rows[i]['txt_changed'],
             main=dict(original=list(range(10))),loro=dict(original=list(range(10)))) for i in T}
 for name,fields in arms.items():
  X={i:np.asarray([[v for k in fields.split() for v in r[k]] for r in rows[i]['data']],dtype=float) for i in ids}
  for group,tr,te in folds:
   assert not set(tr)&set(te) and set(tr)<=set(D)
   if group=='loro':assert not {rows[i]['repo'] for i in tr}&{rows[i]['repo'] for i in te}
   w=fit(X,tr,y)
   for i in te:
    choice=np.argsort(-X[i]@w,kind='stable')[:10].tolist()
    assert len(set(choice))==10 and name not in out[i][group]
    if name in BASE:assert choice==prior[i][group][name],(group,i,name)
    out[i][group][name]=choice
  print(part,name,flush=True)
 o=Path(tag+'-'+part+'.json')
 write(o,{'inputs':shas,'rows':out,'pins':{m:sha((root/m).read_bytes()) for m in ['pool.jl','cross.jl','learn.jl','fields.jl','source.jl','lineage.json']}})
 write(o.with_suffix('.lock'),{'pred':sha(o.read_bytes()),'arms':arms})
if __name__=='__main__':
 assert not sys.flags.optimize
 train(Path(sys.argv[1]),sys.argv[2],ARMS)
