"""Evaluate outcome differences only after verifying immutable decisions. stdlib only."""
from base import *
def sig(a,b):
 w=a+b
 return min(1.,2*sum(math.comb(w,j)for j in range(min(a,b)+1))/2**w)
def evalgroup(rows,labels,logging=False):
 arms=list(rows[0]['picks']);scores={};dif={};logs=[]
 def hit(r,k):return set(r['picks'][k])&set(labels[r['iid']]['gold'])
 def den(r):return labels[r['iid']]['n']
 def total(fn):return sum(fn(r)for r in rows)
 for k in arms:
  scores[k]=dict(hits=total(lambda r:len(hit(r,k))),single=total(lambda r:den(r)==1 and bool(hit(r,k))),
    complete=total(lambda r:den(r)>=2 and len(hit(r,k))==den(r)),swaps=total(lambda r:r['picks'][k]!=r['picks']['T7']),
    ineligible=total(lambda r:not den(r)),macro=round(total(lambda r:len(hit(r,k))/den(r) if den(r)else 0)/max(1,total(lambda r:den(r)>0)),8))
  if k=='full':continue
  w=l=plus=minus=forks=0;rs=Counter()
  for r in rows:
   u=hit(r,'full');v=hit(r,k)
   a=len(u-v);b=len(v-u);plus+=a;minus+=b;w+=a>b;l+=a<b
   forks+=r['picks'][k]!=r['picks']['full']
   rs[r['repo']]+=a-b
   if logging and (a or b):logs.append(dict(iid=r['iid'],against=k,recovered=sorted(u-v),lost=sorted(v-u)))
  dif[k]=dict(gained=plus,lost=minus,net=plus-minus,w=w,l=l,paired_sign=sig(w,l),forks=forks,repo_net=dict(rs),drop_repo_net={h:plus-minus-v for h,v in rs.items()})
 return dict(n=len(rows),targets=total(den),nsingle=total(lambda r:den(r)==1),nmulti=total(lambda r:den(r)>=2),scores=scores,against=dif),logs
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
  Z.append(dict(iid=r['iid'],repo=r['repo'],audit=r['audit'],transfer=r['transfer'],picks={**out,'T7':out['T14']},inside=metadata))
 return Z
def check():
 for f,h in json.loads(Path('freeze.json').read_bytes()).items():
  if f!='matrix.z64'or Path(f).exists():assert sha(f)==h
 R=rows('inputs.jsonl');P=rows('offers.jsonl');L={x['iid']:x for x in rows('labels.jsonl')}
 assert len(R)==len(P)==len(L)==263
 Q={};pairs=[]
 for a in ['minus','full','max_low']:
  Z=resolve(R,P,a)
  U=[r for r in Z if r['inside']]
  names={'matplotlib-23562','pytest-5413','sympy-13647','sympy-16988','matplotlib-23563','sympy-23117'}
  groups=dict(all=Z,audit=[r for r in Z if r['audit']],transfer=[r for r in Z if r['transfer']],drop_prior=[r for r in Z if r['iid'].split('__')[-1] not in names])
  f=[r for r in U if r['picks']['minus']!=r['picks']['full']]
  z=Q[a]=dict(active=len(U),forks=len(f),fork_repos=len({r['repo']for r in f}),inside=Counter(k for r in U for k,v in r['inside'].items()if v))
  for k,g in groups.items():
   y,v=evalgroup(g,L,k=='all')
   y['scores'].pop('T7');y['against'].pop('T7')
   z[k]=y
   for item in v:
    if item['against']!='T7':pairs.append(dict(alert=a,**item))
   print(a,k,{b:c['hits']for b,c in y['scores'].items()})
  print(z['all']['against']['T14'])
 seal('results.json',dump(Q)+'\n');seal('paired.jsonl',''.join(dump(v)+'\n'for v in pairs))
if __name__=='__main__':check()
