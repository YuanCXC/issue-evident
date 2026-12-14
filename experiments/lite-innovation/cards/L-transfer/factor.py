"""Independent paired outcomes of sharing versus enforcing original per-card ownership."""
from pathlib import Path
from collections import Counter
import json,math
def calc():
 rows=list(map(json.loads,open('counts.jsonl')));answer={}
 for name in ['all','discovery','audit']:
  ms=[r['m'] for r in rows if name=='all' or r['split']==name];d={}
  for a,b in [('full','minus'),('lex','local_lex'),('rank','local_rank'),('hash','local_hash')]:
   x=[v[a]['f']-v[b]['f'] for v in ms];w=sum(p>0 for p in x);l=sum(p<0 for p in x)
   assert all(v[a]['n']==v[b]['n'] for v in ms)
   d[a]=dict(shared=sum(v[a]['f'] for v in ms),local=sum(v[b]['f'] for v in ms),w=w,l=l,sign=round(min(1,2*sum(math.comb(w+l,j) for j in range(min(w,l)+1))/2**(w+l)),9))
  answer[name]=d
 return answer
if __name__=='__main__':assert calc()==json.load(open('factor.json'));print('PASS: paired factor summary.')
