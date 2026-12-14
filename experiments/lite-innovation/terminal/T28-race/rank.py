from base import *
import base64,zlib
from fractions import Fraction
def data():
 for a in Path('prior.sha256').read_text().splitlines():
  x,f=a.split('  ');assert sha(f)==x
 return json.loads(zlib.decompress(base64.b64decode(Path('numeric.z64').read_bytes())))
def costs(inc):
 a=[0]*1024
 for mask,n in inc:
  assert 1<=mask<=1023 and n>0
  a[mask]+=n
 for j in range(10):
  b=1<<j
  for m in range(1024):
   if m&b:a[m]+=a[m-b]
 C=[a[1023]-a[1023^m]for m in range(1024)]
 assert C[0]==0 and all(C[1<<j]>0 for j in range(10))
 return C
def obj(v,p,C):
 z=0;q=0
 for j in v:q|=1<<j;z+=p[j]*C[q]
 return z
def dynamic(p,C):
 F=[0]*1024;next_=[0]*1024
 for m in range(1022,-1,-1):
  best=None;space=m^1023
  while space:
   b=space&-space;j=b.bit_length()-1;u=m|b
   val=p[j]*C[u]+F[u]
   if best is None or val<best:best=val;next_[m]=j
   space-=b
  F[m]=best
 ans=[];m=0
 while m<1023:
  j=next_[m];ans.append(j);m|=1<<j
 assert obj(ans,p,C)==F[0]
 return ans
def order(p,C):
 A=list(range(10));z=dict(original=A,full=dynamic(p,C),equal=dynamic([1]*10,C),short=sorted(A,key=lambda j:C[1<<j]),posterior=sorted(A,key=lambda j:-p[j]),ratio=sorted(A,key=lambda j:Fraction(-p[j],C[1<<j])))
 m=0;greedy=[]
 while m!=1023:
  def rule(j):
   delta=C[m|1<<j]-C[m]
   if delta==0:return (0,-p[j])
   return (1,Fraction(-p[j],delta))
  j=min((j for j in A if not m&(1<<j)),key=rule);m|=1<<j;greedy.append(j)
 z['greedy']=greedy
 assert all(sorted(v)==A and obj(v,p,C)>=obj(z['full'],p,C)for v in z.values())
 assert sorted(z['full'])==A
 return z
def calculate(R,P):
 return [{name:order(p['p'],costs(r[name]))for name in ('bare','rich')}for r,p in zip(R,P)]
def encode(V):return base64.b64encode(zlib.compress(dump(V).encode(),9)).decode()+'\n'
def run():
 R=data();P=rows('pred.jsonl')
 assert len(R)==len(P)==263 and all(r['iid']==p['iid']for r,p in zip(R,P))
 V=calculate(R,P);seal('orders.z64',encode(V))
 fs=['PLAN.md','base.py','observe.py','prior.sha256','project.py','rank.py','fit.py','numeric.z64','labels.jsonl','pred.jsonl','orders.z64']
 seal('freeze.json',dump({p:sha(p)for p in fs})+'\n')
 for n in ['rich','bare']:
  shared=sum(any(m&(m-1)for m,k in r[n])for r in R)
  print(n,'shared',shared,'forks', {a:sum(z[n]['full']!=z[n][a]for z in V)for a in V[0][n]})
if __name__=='__main__':run()
