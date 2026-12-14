"""Derive position states and seal same-identity paid bits, never whole prompts."""
import random
from anchor.project import *
def load(path,d):
 b=Path(path).read_bytes();assert sha(b)==d
 return json.loads(b)
def make(intake,workflow):
 R=safe(intake/'reference.jsonl','2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23')
 H=safe(intake/'history.jsonl','42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992')
 G=safe(intake/'score_only.jsonl','5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c')
 A=safe(workflow/'archive.jsonl','8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a',R)
 pool=load('anchor/mask.json','b7809bbd318a0617c74dccfd1333e709c1ab4b382c80dd6fe1ab8b2e9ed4d917')
 oracle=load('anchor/answers.json','0c711a027291a4c3b2f2a692087a658980f0d4e1991fb8aa22118f891a0cd53d')
 pos={};bits={}
 for r in pool:
  i=r['iid'];gold=sorted(set(G[i]['targets']));base={a:(q,kh,idx)for a,q,kh,idx in H[i]['known']}
  for j,k in enumerate(METHODS):
   v=A[i]['arms'][k];q=v['h'];ordered=[sha(dump([i,*u]).encode())for u in v['keys']];sel=v['sel']
   assert (q,sha(dump(ordered).encode()),sel)==base[k]
   u,=[u for u in r['groups']if u['mask']&(1<<j)]
   key=sha(('T29-mask:'+i+':'+q).encode());assert key==u['key']
   order=list(range(len(ordered)));random.Random('198-source-final-'+i).shuffle(order)
   targets=[(idx,ordered.index(g))for idx,g in enumerate(gold)if g in ordered]
   x=[[idx,2*int(t<10)+int(order.index(t)<(len(order)+1)//2)]for idx,t in targets]
   y=[int(t in sel)for _,t in targets]
   assert pos.setdefault(key,x)==x and bits.setdefault(key,y)==y
   assert u['lo']==0 and u['hi']==len(x) and oracle[key]==[sum(y),v['t']]
 assert len(pos)==len(bits)==706
 seal('position.json',(dump(pos)+'\n').encode())
 seal('bits.json',(dump(bits)+'\n').encode())
 print('records',len(pos),'visible',sum(map(len,pos.values())))
if __name__=='__main__':
 import sys
 make(*map(Path,sys.argv[1:3]))
