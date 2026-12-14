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
   assert len(y['pos'])<=c<len(y['pos'])+y['n']
   alt[T.index(v)]=c
  assert len(set(alt))==len(alt)==10 and len(set(alt)-set(D))<=2
  ans[k]=alt
 return dict(iid=y['iid'],repo=y['repo'],audit=y['audit'],transfer=y['transfer'],victim=v,picks=ans)
