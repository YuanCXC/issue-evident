"""Estimate evidence still needed for exact paired total hits. Reuse only historical raw responses by exact identity."""
from reachability import *
def compare(first,second=None,sparse=False):
 R=get(HERE/'reference.jsonl');A=ingest(R,first,sparse);B=ingest(R,second,sparse)
 require(len(R)==263,'bad reference')
 KR=get(HERE/'history.jsonl');L=get(HERE/'score_only.jsonl')
 Z={}
 def one(R):
  c=Counter()
  for i,d in R.items():
   keys=(A[i],B[i]);g=set(L[i]['targets']);seen={}
   for stage,p,keyhash,positions in KR[i]['known']:
    if p in seen:require(seen[p]==(keyhash,positions),'ambiguous historical output')
    seen[p]=(keyhash,positions)
   if A[i][1]==B[i][1]:require(A[i]==B[i],'same prompt with inconsistent metadata')
   lo=hi=0;changed=bool(A[i][1]!=B[i][1]);c.update(n=1,different=int(changed))
   for sign,(v,q,t) in zip((1,-1),keys):
    require(q is not None,'paired comparison needs supplied protocol metadata')
    cap=len(set(v)&g);floor=max(0,10-len(v)+cap);ceil=min(cap,10)
    known=q in seen
    if known:
     keyhash,positions=seen[q]
     require(h(dump(v).encode())==keyhash,'cached digest with inconsistent order')
     floor=ceil=len({v[j]for j in positions}&g)
    if changed:
     c.update(historical_terms=int(known),unseen_terms=int(not known),unseen_zero_cost_score_terms=int(not known and floor==ceil),needed_for_hit_gap=int(not known and floor!=ceil))
     lo+=floor if sign==1 else -ceil;hi+=ceil if sign==1 else -floor
   c.update(min_delta=lo,max_delta=hi)
  return c
 for k in ['all','original_audit','terminal_transfer']:
  Z[k]=one({i:r for i,r in R.items()if k in groups(r)})
 return Z
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('first');p.add_argument('--second');p.add_argument('--sparse',action='store_true')
 a=p.parse_args()
 print(dump(compare(a.first,a.second,a.sparse)))
