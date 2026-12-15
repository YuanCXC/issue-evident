"""Pure arithmetic checks. No target records or task examples."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from score import rank,rr,sig,F
for n in [10,14,50]:
 for sel in [None,*range(n)]:
  order=list(range(n))
  if sel is not None:
   order.remove(sel);order.insert(0,sel)
  for j in [-1,*range(n)]:
   v=rank(sel,j,n);assert v==(order.index(j)+1 if j in order[:10]else 0)
   assert rr(v)==(F(1,v)if v else F(0))
assert sig(3,0)==.25 and sig(1,1)==1 and sig(0,0)==1
print('DIS1 rank checks OK')
