"""No model request. Static join and aggregate projection; no raw issues or sources."""
from io33 import *
from collections import defaultdict
def read(p,h,R):
 return {iid(s):json.loads(s)for s in check(p,h).splitlines()if iid(s)in R}
def f(i,s):return sha(dump([i,s]))[:20]
def derive(C,O,F,T,S,W):
 R=cohort(C)
 assert sha(O.read_bytes())=='8f53d2c6b62cd3b6d17d9750d1c9596500fa010271d679c40c77308c9f979fc5'
 mask={r['id']:r for r in get(O)}
 x=read(T/'input.jsonl','f30be2ecdbc301e0cc15908f450fc905765af37741f5f303cd25417987657fba',R)
 u=read(T/'foundation.jsonl','cfefb08abed17e952e4fead0033ee92bb6c2e215a0e05f6b6e021807d232c0f9',R)
 t=read(T/'train.jsonl','f1b74e0048b88a2b7778f4714eaa5e4e48be73746973ee2d5d946db3aa24580f',{i for i in R if R[i]['split']=='discovery'})
 paths=read(S/'pool.jl','6e14b8b8e32f8c5b7ec9c7d771d8cfb996ebb50b53e5c6f8c6f15a8fdf95c347',R)
 extra=read(S/'imports.jl','3c569a8da502ac7c320b6edfd844de993fb3692d1187e86e79c0bf9b60712f4d',R)
 A=read(W,'8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a',R)
 assert set(R)==set(x)==set(u)==set(A) and len(t)==158
 blocks=defaultdict(dict);out=[]
 for i in x:
  z=mask[aid(i)];v=A[i]['arms']['214D'];assert u[i]['D']==v['sel']and len(x[i]['D']['X'])==10
  assert z['dev']==int(not x[i]['audit']) and z['repo']==x[i]['repo']
  keys=[v['keys'][j]for j in v['sel']];ids=[sha(dump([i,*k]))for k in keys]
  assert ids==z['d']
  pp=[f(i,k[0])for k in keys];first=list(dict.fromkeys(pp))
  assert first==z['files']['implicit']
  new=[g for g in z['files']['fallback']if g not in first]
  wide=list(dict.fromkeys(f(i,p)for p in paths[i]['files'][:10]+extra[i]['extra']if f(i,p)not in first))
  assert set(new)<=set(wide) and len(new)+len(first)==10
  # Anonymous path ids with the scores kept apart until after seat selection.
  out.append(dict(id=aid(i),repo=z['repo'],dev=z['dev'],p=pp,new=new,wide=wide,X=x[i]['D']['X'],ref=z['confidence'][0]))
  if i in t:
   assert z['dev']
   blocks[z['repo']][aid(i)]=t[i]['hits']
 assert len(out)==263 and len(blocks)==12
 F.mkdir(exist_ok=True)
 for k,m in blocks.items():store(str(F/(k+'.json')),m)
 store('pool.b64',out)
 print('Projected 263; development shards',sum(map(len,blocks.values())))
if __name__=='__main__':
 import sys
 derive(*map(Path,sys.argv[1:7]))
