from base import *
def key(r):return digest(('T20-priority:'+r['iid']).encode())
def allocate(r,k,mode,byrepo=False):
 n=len(r)//5
 if not byrepo:return set(z['iid']for z in sorted(r,key=lambda z:(-z[mode][k],key(z)))[:n])
 g=defaultdict(list)
 for z in r:g[z['repo']].append(z)
 count={h:n*len(v)//len(r)for h,v in g.items()}
 for h in sorted(g,key=lambda h:(-n*len(g[h])%len(r)if n*len(g[h])%len(r)else len(r),h))[:n-sum(count.values())]:count[h]+=1
 assert sum(count.values())==n
 return {z['iid']for h,v in g.items()for z in sorted(v,key=lambda z:(-z[mode][k],key(z)))[:count[h]]}
def ap(data,score,stable=True):
 z=sorted(zip(score,data),key=lambda v:-v[0]);n=0;area=0.;prev=0
 for j,(s,y)in enumerate(z,1):
  n+=y
  if stable or j==len(z)or s!=z[j][0]:
   area+=(n-prev)*n/j;prev=n
 return area/n
def geom(R,L,mode):
 q=sorted([r for r in R if L[r['iid']][mode]>=0],key=key);y=[L[r['iid']][mode]for r in q]
 z={};t={r['iid']for r in q if L[r['iid']][mode]};seen={r['iid']for r in q}
 for k in R[0][mode]:
  a=allocate(R,k,mode);b=allocate(R,k,mode,True)
  assert len(a)==len(b)==len(R)//5
  v=[r[mode][k]for r in q];f=allocate(R,'full',mode)
  z[k]=dict(AP=round(ap(y,v),9),AP_group_ties=round(ap(y,v,False),9),captured=len(a&t),known_no_miss=len((a&seen)-t),unknown=len(a-seen),stratified_capture=len(b&t),
   new=sorted((f-a)&t),lost=sorted((a-f)&t),alarm_changes=len(a-f))
 return dict(n=len(R),known=len(q),positive=len(t),alarms=len(R)//5,methods=z)
def flip(R,L):
 import numpy as np
 q=sorted([r for r in R if L[r['iid']]['T14']>=0],key=key)
 a,b=np.array([[r['T14'][k]for r in q]for k in ['full','minus']]);y=np.array([L[r['iid']]['T14']for r in q])
 def aps(v):
  z=y[np.argsort(-v,axis=1,kind='stable')];return (np.cumsum(z,axis=1)*z/np.arange(1.,1+len(q))).sum(axis=1)/y.sum()
 obs=abs(ap(y,a)-ap(y,b));rng=np.random.default_rng(20);s=0
 for _ in range(100):
  x=rng.random((200,len(q)))<.5
  s+=int((abs(aps(np.where(x,a,b))-aps(np.where(x,b,a)))>=obs-1e-12).sum())
 return (s+1)/20001
def check():
 for k,h in json.loads(Path('freeze.json').read_bytes()).items():assert sha(k)==h,k
 R=rows('pred.jsonl');L={x['iid']:x for x in rows('score.jsonl')};assert len(R)==len(L)==263
 result={}
 for mode in ['T14','D']:
  groups={'all':R,'audit':[x for x in R if x['audit']],'transfer':[x for x in R if x['transfer']]}
  groups.update({'drop_'+h:[x for x in R if x['repo']!=h]for h in sorted({x['repo']for x in R})})
  result[mode]={g:geom(r,L,mode)for g,r in groups.items()}
  for name in ['all','audit','transfer']:
   z=result[mode][name]
   print(mode,name,'n,positive,alerts:',z['n'],z['positive'],z['alarms'])
   print('AP, captured, unknown, stratified:',[(k,round(v['AP'],4),v['captured'],v['unknown'],v['stratified_capture'])for k,v in z['methods'].items()])
 result['flip']=flip(R,L);print('p',result['flip'])
 seal('summary.json',dump(result)+'\n')
if __name__=='__main__':check()
