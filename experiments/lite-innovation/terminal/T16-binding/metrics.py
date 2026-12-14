from base import *
import random,itertools
def signflip(d):
 d=[v for v in d if abs(v)>1e-13]
 obs=abs(sum(d))-1.e-12
 if len(d)<16:return sum(abs(sum(s*v for s,v in zip(a,d)))>=obs for a in itertools.product((-1,1),repeat=len(d)))/2**len(d)
 rng=random.Random(1515)
 t=sum(abs(sum(v if rng.getrandbits(1)else -v for v in d))>=obs for _ in range(20000))
 return (t+1)/20001
def point(a,z):
 t=set(z['gold']);x=[j+1 for j,s in enumerate(a)if s in t]
 head=min(x or [0]);d=sum(1/math.log2(1+j)for j in x)/sum(1/math.log2(2+j)for j in range(min(10,z['n'])))
 return [1/head if head else 0,int(head==1),int(1<=head<=3),int(1<=head<=5),head or 10,d,len(x)]
def metrics(R,P,L,mode,group):
 ix=[j for j,r in enumerate(R)if group(r) and L[j]['n']]
 result={}
 names=['MRR','H1','H3','H5','read','nDCG','hits']
 for k in P[0][mode]:
  v=[point(P[j][mode][k],L[j])for j in ix];a={n:sum(y)/len(ix) if n in ('MRR','read','nDCG')else sum(y) for n,y in zip(names,zip(*v))}
  result[k]=a
  if k=='full':continue
  A=[point(P[j][mode]['full'],L[j])[0]-v[i][0]for i,j in enumerate(ix)]
  a.update(early=sum(d>0 for d in A),late=sum(d<0 for d in A),rr_delta=sum(A)/len(A),flip=signflip(A))
  g=[R[j]['repo']for j in ix]
  a['remove_repo']={h:sum(d for d,u in zip(A,g)if h!=u)/sum(h!=u for u in g)for h in sorted(set(g))if len(set(g))>1}
 assert len({a['hits']for a in result.values()})==1
 return dict(n=len(ix),arms=result)
def check():
 for k,h in json.loads(Path('freeze.json').read_bytes()).items():assert sha(k)==h,k
 R=rows('input.jsonl');P=rows('order.jsonl');L=rows('labels.jsonl')
 assert len(R)==len(P)==len(L)==263
 for r,p,l in zip(R,P,L):
  assert r['iid']==l['iid']==p['iid']
  for u in ['D','T14']:
   assert p[u]['original']==r[u] and all(len(a)==len(set(a))==10 and set(a)==set(r[u])for a in p[u].values())
 result={};pairs=[]
 for u in ['D','T14']:
  result[u]={}
  for k,fn in {'all':lambda r:True,'audit':lambda r:r['audit'],'transfer':lambda r:r['transfer']}.items():
   z=result[u][k]=metrics(R,P,L,u,fn)
   print(u,k,z['n'],[(s,round(m['MRR'],5),m['H1'],m['H3'])for s,m in z['arms'].items()])
  for r,p,l in zip(R,P,L):
   if not l['n']:continue
   ranks={k:next((j+1 for j,x in enumerate(a)if x in l['gold']),0)for k,a in p[u].items()}
   if len(set(ranks.values()))>1:pairs.append(dict(iid=r['iid'],mode=u,ranks=ranks))
 print('T14 direct',result['T14']['all']['arms']['minus'])
 print('T14 original',result['T14']['all']['arms']['original'])
 assert result['T14']['all']['arms']['full']['hits']==193 and result['D']['all']['arms']['full']['hits']==184
 seal('summary.json',dump(result)+'\n');seal('paired.jsonl',''.join(dump(v)+'\n'for v in pairs))
if __name__=='__main__':check()
