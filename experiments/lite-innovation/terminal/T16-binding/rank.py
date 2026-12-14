"""Order the frozen lists from their original presentations. Fit only on cross-repository D lists."""
import os
for name in ('MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','OMP_NUM_THREADS'):os.environ[name]='1'
from base import *
import numpy as np
from scipy.optimize import minimize
def train(X):
 Z=np.stack([s for s,t in X])
 target=np.stack([s[t].mean(axis=0)for s,t in X]).sum(axis=0)
 def f(w):
  a=Z@w;b=a.max(axis=1);p=np.exp(a-b[:,None]);u=p.sum(axis=1)
  value=(b+np.log(u)).sum()-w@target+.5*(w@w)
  grad=(Z*(p/u[:,None])[:,:,None]).sum(axis=(0,1))-target+w
  return value,grad
 p=minimize(f,np.zeros(Z.shape[-1]),jac=True,method='L-BFGS-B',options=dict(maxiter=200,ftol=1e-12,gtol=1.e-7))
 assert p.success
 return p.x
def score(r,j):
 D=r['D'];uid=r['iid'];n=r['n'];v=r['value'];a,b,p,w,*body=v[str(j)];s=D.index(j) if j in D else 10
 vote=np.array([1/a,1/b,(21-a)/20,(21-b)/20,a<=10,b<=10,p])
 lex=np.array(body)/100
 table=(n-j)/n if j<n else 0;show=(n-w)/n if w>=0 else 0
 pos=np.array([(10-s)/10,s==0,s<=2,s<5,1/(s+1) if s<10 else 0,table,show,1/(j+1) if j<n else 0,1/(w+1) if w>=0 else 0,j<n])
 def mismatch(arr):
  if j not in D:return np.zeros(8)
  t=arr[s];win=sum(k<t for k in arr[s+1:]);loss=sum(k>t for k in arr[:s])
  net=sum(1 for h in range(10)for k in range(h+1,10)if arr[h]>arr[k])/45
  before=int(s>0 and arr[s-1]+1==arr[s]);after=int(s<9 and arr[s]+1==arr[s+1])
  return np.array([win/9,loss/9,win/max(1,9-s),loss/max(1,s),net*(10-s)/10,before,after,
    sum(arr[z+1]==arr[z]+1 for z in range(9))*(10-s)/90])
 letter=mismatch(D);space=mismatch([v[str(t)][3]for t in D])
 def fake(z):
  k=sorted(range(n),key=lambda j:digest((uid+'T15'+z+str(j)).encode()))
  return mismatch([k.index(t)for t in D])
 f=np.concatenate([vote,lex,pos])
 cross=np.concatenate([np.array([1/a,1/b,p,(10-s)/10,s==0,s<5,lex[2],lex[6]])*k for k in (table,show)])
 return dict(full=np.r_[f,letter,space],minus=f,no_id=np.r_[f,space],no_shown=np.r_[f,letter],placebo=np.r_[f,fake('alpha'),fake('beta')],interaction=np.r_[f,cross],
     source_only=lex,rank_vote=vote,rrf=1/(60+a)+1/(60+b)+1/(61+s),source_simple=lex[1]+lex[2]+lex[5]+lex[6],original=-s)

def prepare():
 R=rows('input.jsonl');X=rows('fields.jsonl');A={};N={}
 for mode in ['D','T14']:
  bank=[]
  for r,x in zip(R,X):
   assert x['iid']==r['iid']
   def local(j):
    x0=x['X'][str(j)];a=np.asarray(x0 if x0 else [0]*37)/100
    return np.r_[float(x0 is not None),a]
   y=r[mode];M=np.stack([local(j)for j in y]);m=np.stack([score(r,j)['minus']for j in y])
   words=M[:,:12];role=M[:,12:22];bind=M[:,22:30];near=M[:,30:]
   base=np.c_[m,words];basic=np.c_[base,role]
   perm=np.roll(bind,1,axis=0)
   bank.append(dict(full=np.c_[basic,bind],minus=basic,no_roles=base,adjacent=np.c_[basic,near],rotated=np.c_[basic,perm],
        frames=words[:,1]*4+words[:,2]*2+words[:,3],original=-np.arange(10)))
  for k in bank[0]:
   h=np.stack([b[k]for b in bank])
   if h.ndim==2:N[mode,k]=h
   else:A[mode,k]=h
 return R,A,N
def run():
 R,A,S=prepare();L=Path('labels.jsonl').read_text().splitlines();res=[dict(iid=r['iid'],D={},T14={}) for r in R]
 for mode in ['D','T14']:
  for j,r in enumerate(R):
   for (u,arm),z in S.items():
    if u==mode:res[j][mode][arm]=(r[mode].copy() if arm=='original' else [r[mode][int(k)]for k in np.argsort(-z[j],kind='stable')])
 for g in sorted(set(x['repo']for x in R)):
  known=[];test=[]
  for j,r in enumerate(R):
   if r['repo']==g:test.append(j);continue
   if r['audit']:continue
   l=json.loads(L[j]);assert l['iid']==r['iid'];t=[p for p,v in enumerate(r['D'])if v in l['gold']]
   if t:known.append((j,t))
  for mode,arm in A:
   if mode!='D':continue
   w=train([(A['D',arm][j],t)for j,t in known])
   for u in ['D','T14']:
    for j in test:
     ix=np.argsort(-np.round(A[u,arm][j]@w,7),kind='stable')
     res[j][u][arm]=[R[j][u][int(s)]for s in ix]
 for z,old in zip(res,rows('old.jsonl')):
  assert old['iid']==z['iid']
  for mode in ('D','T14'):
   for k,v in old[mode].items():z[mode]['T15_'+k]=v
 for r,z in zip(R,res):
  for u in ('D','T14'):
   assert all(len(set(a))==len(a)==10 and set(a)==set(r[u])for a in z[u].values())
 forks=[r for r,z in zip(R,res)if z['T14']['full'][0]!=z['T14']['minus'][0]]
 print('head forks',len(forks),'repos',len({r['repo']for r in forks}))
 seal('order.jsonl',''.join(dump(z)+'\n'for z in res))
 fs=['PLAN.md','base.py','extract.py','fields.jsonl','cohort.json','old.jsonl','metadata.json','observe.py','input.jsonl','rank.py','order.jsonl','labels.jsonl']
 seal('freeze.json',dump({k:sha(k)for k in fs})+'\n')
 print('sealed',sha('order.jsonl'))
if __name__=='__main__':run()
