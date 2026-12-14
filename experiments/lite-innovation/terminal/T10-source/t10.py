"""Freeze eligibility, direct ablations and a label-blind power screen for the T10 policy."""
from pathlib import Path
from collections import Counter
import json,hashlib,math
def h(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def js(a):return json.dumps(a,separators=(',',':'),sort_keys=True)
def rows(f):return list(map(json.loads,Path(f).read_bytes().splitlines()))
def write(f,t):
 p=Path(f);b=(t+'\n').encode()
 if p.exists():assert p.read_bytes()==b
 else:p.write_bytes(b)
def choose(r):
 O=set(r['original']);S=set(r['base']);V=r['victim'];a=r['f']
 assert V in O and len(O)==len(S)==10 and len(S-O)<=1 and len(a)==len(r['pos'])
 J=sorted(set(range(len(a)))-O-set(r['old_eligible']))
 assert not S&set(J)
 df=Counter(t for v in a if v for t in v[0])
 def w(words):return sum(1/df[t]for t in sorted(words))
 X={};R={};trigger={'X':False,'R':False}
 for j in J:
  if not a[j]:continue
  W,D,E,ex,lit,emit,proof,returns=a[j]
  rank=(-r['pos'][j][1],-r['pos'][j][0],-j)
  if ex+lit:
   trigger['X']|=bool(emit+proof)
   X[j]=[(proof,emit,lit,ex),(lit,ex),w(W),0]
  if W and returns:
   trigger['R']|=bool(E)
   R[j]=[w(set(D+E)),w(D),w(W),0]
 def get(label,pool):
  if not trigger[label]:return dict(pool=[],offers=[])
  proposals=[]
  for n in range(4):
   winner=max(pool,key=lambda j:(pool[j][n],-r['pos'][j][1],-r['pos'][j][0],-j))
   proposals.append(winner)
  return dict(pool=sorted(pool),offers=proposals)
 return dict(iid=r['iid'],X=get('X',X),R=get('R',R))
def decide(P,k):
 act=[r for r in P if r[k]['offers']];fork=[r for r in act if r[k]['offers'][0]!=r[k]['offers'][1]]
 nrepo=len({r['iid'].split('__')[0]for r in fork})
 return dict(active=len(act),forks=len(fork),repositories=nrepo,score=bool(len(fork)>=6 and nrepo>=2))
if __name__=='__main__':
 R=rows('projected.jsonl'); assert len(R)==263 and len({r['iid']for r in R})==263
 P=list(map(choose,R));write('offers.jsonl','\n'.join(map(js,P)))
 gate={k:decide(P,k)for k in ('X','R')};write('screen.json',js(gate))
 write('sealed.json',js({p:h(p)for p in ['PLAN.md','projected.jsonl','offers.jsonl','binding.json','screen.json','t10.py']}))
 print(js(gate))
