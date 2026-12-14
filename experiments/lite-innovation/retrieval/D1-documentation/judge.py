"""Paired discovery cross-fitting, fixed ranking and no evaluation-label access before sealing."""
import os
for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','BLIS_NUM_THREADS']:os.environ[k]='1'
from pathlib import Path
import hashlib,math,json,sys
import scipy.optimize
import numpy as np
from collections import Counter
def read(path):
 return {r['iid']:r for r in map(json.loads,open(path))}
def block(i):return int(hashlib.sha256(('file-fold-v1:'+i).encode()).hexdigest(),16)%5
def repo(i):return i.split('__')[0]
def rk(k):return [1/k,1/math.sqrt(k),float(k<=3),float(k==1),1.] if k else [0.,0.,0.,0.,0.]
def fit(V,tr,target):
 idx=[i for i in tr if target[i]>=0];m=V[idx[0]].shape[1];n=len(idx);shift=np.full((n,50),-1e10);X=np.zeros((n,50,m))
 for a,i in enumerate(idx):
  X[a,:len(V[i])]=V[i];shift[a,:len(V[i])]=0.
 positive=X[np.arange(n),[target[i] for i in idx]].sum(0);flat=X.reshape(-1,m)
 def loss(w):
  h=(flat@w).reshape(n,50)+shift;off=h.max(1);exp=np.exp(h-off[:,None]);den=exp.sum(1)
  return ((np.log(den)+off).sum()-positive@w+.5*w@w,(exp/den[:,None]).ravel()@flat-positive+w)
 opt=scipy.optimize.minimize(loss,np.zeros(m),jac=True,method='L-BFGS-B',options={'ftol':1e-10,'maxiter':300})
 assert opt.success
 return opt.x
def predict(data,root,arm):
 feat={}
 for fn in sorted(Path(data).glob('doc-*.jl')):
  q=read(fn);assert not (set(q)&set(feat));feat.update(q)
 prior=read(root/'cross.jl');pool=read(root/'pool.jl');src=read(root/'source.jl');fields=read(root/'fields.jl');learn=read(root/'learn.jl');ids=sorted(prior)
 assert len(ids)==263 and set(feat)==set(prior)
 trn=[i for i in ids if i in learn];aud=[i for i in ids if i not in learn];assert len(trn)==177 and len(aud)==86
 y={i:pool[i]['files'].index(learn[i]['file']) if learn[i]['file'] in pool[i]['files'] else -1 for i in trn}
 groups=[('main',[i for i in trn if block(i)!=k],[i for i in trn if block(i)==k]) for k in range(5)]+[('main',trn,aud)]
 for r in sorted(set(map(repo,ids))):groups.append(('loro',[i for i in trn if repo(i)!=r],[i for i in ids if repo(i)==r]))
 out={i:dict(iid=i,split='discovery' if i in trn else 'audit',main={},loro={}) for i in ids}
 for tag in ('main','loro'):
  for i in ids:
   out[i][tag]['original']=list(range(10));out[i][tag]['fields']=prior[i][tag]['fields']
 base={}
 for i in ids:
  rows=[]
  for j,(a,b,c) in enumerate(zip(pool[i]['obs'],src[i]['x'],fields[i]['x']),1):
   mr,four,*_=a[0];rows.append(rk(j)+rk(mr)+rk(four)+b[0]+b[1]+c)
  base[i]=np.asarray(rows,dtype=float)
 methods={'verify':[],'literal':['literal'],'D1minus':['literal','module'],'D1':['literal','provider']}
 if arm=='D2':methods.update({'placebo':['literal','provider','dedup'],'D2':['literal','provider','masked']})
 for m,keys in methods.items():
  Z={i:np.column_stack([base[i]]+[feat[i][k] for k in keys]) for i in ids}
  for tag,tr,te in groups:
   assert not (set(tr)&set(te)) and set(tr)<=set(trn)
   co=fit(Z,tr,y)
   for i in te:
    order=np.argsort(-Z[i]@co,kind='stable')[:10].tolist()
    if m=='verify':assert order==prior[i][tag]['fields'],i
    else:out[i][tag][m]=order
 raw=''.join(json.dumps(a,sort_keys=True,separators=(',',':'))+'\n' for a in out.values())
 (Path(data)/(arm+'.jl')).write_text(raw)
 summary=dict(files=len(ids),doc_mentions=sum(f['mentions'] for f in feat.values()),doc_mentions_grounded=sum(f['grounded'] for f in feat.values()),top_alias_active=sum(f['topAlias']>0 for f in feat.values()),provider_vectors_changed=sum(f['module']!=f['provider'] for f in feat.values()),masked_vectors_changed=sum(f['masked']!=f['provider'] for f in feat.values()),ordinary_control_exact=2*len(ids),predict_sha256=hashlib.sha256(raw.encode()).hexdigest())
 (Path(data)/(arm+'-lock.json')).write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n')
 print(summary)
def paired_test(a):
 d=a[a!=0];obs=abs(d.sum())-1e-10
 if len(d)<=17:
  v=np.array([0.])
  for s in d:v=np.r_[v+s,v-s]
  return float((abs(v)>=obs).mean())
 gen=np.random.default_rng(386);k=sum(int((abs((2*gen.integers(0,2,(512,len(d)))-1)@d)>=obs).sum()) for _ in range(64))
 return (k+1)/32769
def score(data,root,arm):
 lock=json.loads((data/(arm+'-lock.json')).read_text());p=data/(arm+'.jl')
 assert hashlib.sha256(p.read_bytes()).hexdigest()==lock['predict_sha256']
 pred=read(p);truth=read(root/'truth.jl');pool=read(root/'pool.jl');result={'input':lock}
 if arm=='D2':
  p1=read(data/'D1.jl')
  assert all(pred[i][tag][m]==p1[i][tag][m] for i in pred for tag in ['main','loro'] for m in p1[i][tag])
 for tag in ['main','loro']:
  for sub in ['discovery','audit','all']:
   ids=[i for i,j in pred.items() if sub=='all' or j['split']==sub];metrics={};rr={};vs={}
   for m in pred[ids[0]][tag]:
    ranks=[]
    for i in ids:
     v=[pool[i]['files'][j] for j in pred[i][tag][m]];assert len(v)==len(set(v))==10
     f=truth[i]['file'];ranks.append(1/(v.index(f)+1) if f in v else 0.)
    rr[m]=np.array(ranks)
    metrics[m]=dict(h1=sum(z==1 for z in ranks),h10=sum(z>0 for z in ranks),mrr=float(rr[m].mean()))
   for m in metrics:
    if m==arm:continue
    d=rr[arm]-rr[m]; dh=(rr[arm]>0).astype(int)-(rr[m]>0).astype(int)
    vs[m]=dict(h10_gain=int((dh>0).sum()),h10_loss=int((dh<0).sum()),delta=float(d.mean()),wins=int((d>0).sum()),losses=int((d<0).sum()),p=paired_test(d),changed_order=sum(pred[i][tag][arm]!=pred[i][tag][m] for i in ids),changed_membership=sum(set(pred[i][tag][arm])!=set(pred[i][tag][m]) for i in ids))
   result[tag+' '+sub]=dict(n=len(ids),metrics=metrics,versus=vs)
   print(tag,sub,' '.join(('%s %.5f %d'%(k,v['mrr'],v['h10'])) for k,v in metrics.items()))
 (data/(arm+'-summary.json')).write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':
 cmd,local,archive,arm=sys.argv[1:];assert arm in ['D1','D2']
 (predict if cmd=='predict' else score)(Path(local),Path(archive),arm)
