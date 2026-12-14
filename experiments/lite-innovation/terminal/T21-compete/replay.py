import os
for k in ['OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS']:os.environ[k]='1'
from project import *
import numpy as np
from scipy.optimize import minimize
def calc(q,x):
 I=[j for j in range(q['count'])if j not in q['D']];O=[j for j in I if j>=q['n']];A=[j for j in I if j<q['n']]
 assert I==A+O
 return I,A,O
def blocks(q,X,kind):
 I,A,O=calc(q,X)
 z=np.r_[np.zeros(len(A)),np.ones(len(O))];x=X[I]
 comp=np.r_[np.full(len(A),-math.log(len(A))),np.full(len(O),-math.log(len(O)))]
 if kind=='minus':comp[:]=0
 if kind=='individual':x=np.c_[x,x*z[:,None]]
 return np.c_[x,z],comp
def fit(T):
 size=np.array([len(x)for x,d,t in T]);b=np.cumsum(size)-size
 X=np.concatenate([x for x,d,t in T]);off=np.concatenate([d for x,d,t in T])
 target=np.stack([x[t].mean(axis=0)for x,d,t in T]).sum(0)
 def obj(w):
  u=X@w+off;v=np.maximum.reduceat(u,b);a=np.exp(u-np.repeat(v,size));z=np.add.reduceat(a,b)
  e=(v+np.log(z)).sum()-target@w+.5*w@w
  return e,X.T@(a/np.repeat(z,size))-target+w
 r=minimize(obj,np.zeros(X.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':200,'ftol':1e-12});assert r.success
 return r.x
def generate(R,X):
 L=Path('labels.jsonl').read_text().splitlines();P=[dict(y['simple'])for y in R]
 for repo in sorted({r['repo']for r in R}):
  test=[j for j,r in enumerate(R)if r['repo']==repo]
  train=[j for j,r in enumerate(R)if r['repo']!=repo and not r['audit']]
  for kind in ['full','minus','individual']:
   T=[]
   for j in train:
    y=R[j];t=json.loads(L[j]);assert y['iid']==t['iid'];I,_,_=calc(y,X[j])
    truth=[p for p,k in enumerate(I)if k in t['gold']]
    if truth:T.append((*blocks(y,X[j],kind),truth))
   w=fit(T)
   for j in test:
    y=R[j];i,a,o=calc(y,X[j]);F,d=blocks(y,X[j],kind)
    v=np.round(F@w+d,7)
    def best(u):return i[max((s for s,k in enumerate(i)if k in u and k not in y['T14']),key=lambda s:v[s])]
    P[j][kind]=best(set(i))
    if kind=='full':P[j].update(inside=best(set(a)),outside=best(set(o)))
 return P
def calculate():
 R=rows('inputs.jsonl');n=sum(r['count']for r in R)
 b=base64.b64decode(Path('matrix.z64').read_text().strip(),validate=True);z=zlib.decompressobj();a=z.decompress(b,n*20+1)
 assert z.eof and not z.unused_data and len(a)==n*20 and n==126574
 X=np.split(np.frombuffer(a,dtype=np.uint8).reshape(n,20)/100,np.cumsum([r['count']for r in R])[:-1])
 return R,generate(R,X)
def resolve(R,P,alert):
 chosen=sorted(range(len(R)),key=lambda j:(-R[j]['alarms'][alert],digest(('T20-priority:'+R[j]['iid']).encode())))[:52]
 Z=[]
 for j,(r,a) in enumerate(zip(R,P)):
  out=dict(D=r['D'],T14=r['T14']);metadata={}
  for k,v in a.items():
   t=r['T14'].copy()
   if j in chosen and not r['prior']:
    assert v not in t and v not in r['D'] and r['old']in t
    t[t.index(r['old'])]=v;metadata[k]=int(v<r['n'])
   assert len(t)==len(set(t))==10
   out[k]=t
  Z.append(dict(iid=r['iid'],repo=r['repo'],audit=r['audit'],transfer=r['transfer'],picks=out,inside=metadata))
 return Z
def run():
 R,P=calculate();seal('offers.jsonl',''.join(dump(z)+'\n'for z in P))
 for k in ['minus','full','max_low']:
  Z=resolve(R,P,k);f=[r for r in Z if r['picks']['full']!=r['picks']['minus']]
  print(k,'active',sum(bool(v['inside'])for v in Z),'forks',len(f),len({r['repo']for r in f}),'inside',Counter((v['inside']['full'],v['inside']['minus'])for v in Z if v['inside']))
 fs=['PLAN.md','project.py','observe.py','replay.py','base.py','metadata.json','inputs.jsonl','labels.jsonl','matrix.z64','offers.jsonl']
 seal('freeze.json',dump({k:sha(k)for k in fs})+'\n')
 print(sha('offers.jsonl'))
if __name__=='__main__':run()
