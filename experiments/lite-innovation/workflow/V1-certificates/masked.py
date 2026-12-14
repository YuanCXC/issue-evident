"""V1. Offline masked certificate scheduling. No localization or runtime claims.
Input: exact compact W10 matrix; the callback alone sees the opened answers.
"""
from collections import defaultdict
from pathlib import Path
import numpy as np, itertools, hashlib, json, sys
H='07c56d165c038e0f995569ea8dcdfd8efd74e023547dab57505b39c832947b63'
def problem(rows,pairs):
 # signed upper-lower variation; same query across transitions has one response.
 hit={};tokens={};meta={};aux=defaultdict(dict)
 for r in rows:
  for q,w,g,y,t in r[2:]:
   assert w-g.bit_count()>=10 and g.bit_count()<=10 and y&~g==0
   assert q not in hit or (hit[q],tokens[q],meta[q])==(y,t,g)
   hit[q],tokens[q],meta[q]=y,t,g
  for k,(a,b) in enumerate(pairs):
   u,v=r[2+a],r[2+b]
   if u[0]==v[0]:continue
   for c,d,s in [(u,v,-1),(v,u,1)]:
    for j,mask in enumerate([c[2],c[2]&~d[2]]):
     if mask:aux[c[0]][k*2+j]=(mask,s)
 keys=sorted(aux);n=2*len(pairs)
 W=np.zeros((len(keys),n),np.int64);truth=W.copy()
 for idx,q in enumerate(keys):
  for j,(mask,s) in aux[q].items():
   W[idx,j]=s*mask.bit_count()
   truth[idx,j]=s*(mask&hit[q]).bit_count()
 def reveal(k):
  q=keys[k];return truth[k],hit[q].bit_count(),meta[q].bit_count(),tokens[q]
 return W,reveal,truth.sum(axis=0)
def schedule(matrix,reveal,mode):
 W=matrix.copy();m=W.shape[1]//2;lo=np.minimum(W,0).sum(0);hi=np.maximum(W,0).sum(0)
 sets=np.full(m,-1,int);res=np.zeros(m,bool)
 n=t=h=g=0;seen=set()
 while True:
  ok=(lo.reshape(m,2)>0).all(1);bad=(hi.reshape(m,2)<=0).any(1)
  done=(ok|bad)&(sets<0);sets[done]=n;res[done]=ok[done]
  if np.all(sets>=0):break
  active=(sets<0).repeat(2)&(lo<=0)&(hi>0)
  prob=(1+h)/(2+g)
  if mode=='no_history':prob=.5
  if mode=='static_majority':prob=.9
  if mode=='same_positive':prob=.9
  # E[final net] = lower bound + expected remaining progress.
  exp=lo+np.maximum(W,0).sum(0)*prob-np.minimum(W,0).sum(0)*(1-prob)
  want=np.zeros(len(lo))
  for p in np.nonzero(sets<0)[0]:
   a=[b for b in (2*p,2*p+1) if active[b]]
   j=min(a,key=lambda j:(exp[j],hi[j],j))
   if exp[j]<=0 and mode!='same_positive':want[j]=-1
   else:want[a]=1
  cols=np.nonzero(want)[0];B=W[:,cols]
  gain=np.where(B*want[cols]>0,prob,1.-prob)*abs(B)
  if mode=='no_direction':gain=abs(B)*.5
  gaps=np.where(want[cols]>0,1-lo[cols],hi[cols])
  score=gain/gaps
  if mode=='same_positive':score=gain
  priority=score.max(axis=1) if mode=='no_sharing' else score.sum(axis=1)
  if mode=='fixed_index':priority=(abs(B).sum(1)>0).astype(float)
  ix=int(np.round(priority,12).argmax())
  assert priority[ix]>0 and ix not in seen
  seen.add(ix)
  delta,yes,total,cost=reveal(ix)
  n+=1;t+=cost;h+=yes;g+=total
  lo+=delta-np.minimum(W[ix],0);hi+=delta-np.maximum(W[ix],0)
  W[ix,:]=0
 return dict(count=n,tokens=int(t),stop_sum=int(sets.sum()),at=sets.tolist(),passed=res.tolist())
def main(path):
 raw=Path(path).read_bytes();assert hashlib.sha256(raw).hexdigest()==H
 rows=list(map(json.loads,raw.splitlines()));results={}
 for named,X in [('all',rows),('out28',[r for r in rows if r[0]])]:
  for comp,pairs in [('adj',[(i,i+1)for i in range(4)]),('allpairs',list(itertools.permutations(range(5),2)))]:
   W,callback,actual=problem(X,pairs)
   out=results[named+'_'+comp]={}
   for a in ['full','no_history','no_direction','no_sharing','static_majority','same_positive','fixed_index']:
    out[a]=schedule(W,callback,a)
    assert out[a]['passed']==(actual.reshape(-1,2)>0).all(1).tolist()
 print(json.dumps(results,sort_keys=True))
if __name__=='__main__':main(sys.argv[1])

