"""Resolve a single outside-table function *after* an unchanged 214-D call. No labels or new prompting."""
import json,hashlib,math
from collections import Counter,defaultdict
from pathlib import Path
def digest(x):return hashlib.sha256(x).hexdigest()
def sha(p):return digest(Path(p).read_bytes())
def dump(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def rows(p):return list(map(json.loads,Path(p).read_text().splitlines()))
def seal(p,txt):
 b=txt.encode();p=Path(p)
 if p.exists():assert p.read_bytes()==b,p
 else:p.write_bytes(b)
def victim(y):
 D=y['D'];T=y['T7']
 def cost(j):
  a,b,p=y['pos'][j]
  return ((a<=10)+(b<=10)+p,-b,-a,-D.index(j))
 return min(set(D[5:])&set(T),key=cost)
def act(y,a):
 D=y['D'];T=y['T7'];v=victim(y)
 ans={'D':D,'T7':T}
 for k,c in a.items():
  alt=T.copy()
  if c is not None:
   assert len(y['pos'])<=c<len(y['pos'])+len(y['c'])
   alt[T.index(v)]=c
  assert len(set(alt))==len(alt)==10 and len(set(alt)-set(D))<=2
  ans[k]=alt
 return dict(iid=y['iid'],repo=y['repo'],audit=y['audit'],transfer=y['transfer'],victim=v,picks=ans)
def choose(y):
 n=len(y['pos']);pool=range(n,n+len(y['c']))
 sets=dict(full=y['D'],by_order=range(10),all_anchors=range(n),T7_anchors=y['T7'],
    shuffled=sorted(range(n),key=lambda j:digest((y['iid']+':T11:'+str(j)).encode()))[:10])
 arms={k:None for k in (*sets,'minus','start','interval','lex','wide')}
 if y['c']:
  arms.update(y['sref']);arms['wide']=n
  for k,U in sets.items():
   def pair(j):
    z=y['c'][j-n]
    def score(mask):return max((1/(1+d)for u,d in enumerate(z) if d>=0 and mask(u)),default=0)
    p=score(lambda u:u in U);m=score(lambda u:u not in U)
    return (round(p-m,12),p)
   arms[k]=max(pool,key=pair)
   if k=='full':arms['minus']=max(pool,key=lambda j:pair(j)[1])
  assert None not in arms.values()
 return act(y,arms)
def commit(Z):
 forks=[z for z in Z if z['picks']['full']!=z['picks']['minus']]
 assert len(Z)==len({z['iid']for z in Z})==263 and sum(z['audit']for z in Z)==86 and sum(z['transfer']for z in Z)==141
 print('direct forks',len(forks),'in',len({z['repo']for z in forks}),'repositories')
 seal('prediction.jsonl',''.join(dump(z)+'\n'for z in Z))
 print('predictions:',sha('prediction.jsonl'))
 seal('freeze.json',dump({k:sha(k)for k in ['PLAN.md','replay.py','input.jsonl','prediction.jsonl']})+'\n')
 assert len(forks)>=6 and len({z['repo']for z in forks})>=2
if __name__=='__main__':commit(list(map(choose,rows('input.jsonl'))))
