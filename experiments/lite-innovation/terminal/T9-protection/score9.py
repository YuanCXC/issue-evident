"""Descriptive comparisons after the T9 predictions have been sealed."""
from t9 import *
from collections import Counter
import math
old=set('django-11001 django-12470 django-11910 django-16041 django-11630 django-13230 django-13315 django-13265 django-11583 django-12284 pytest-5221 pytest-5692 matplotlib-22711 matplotlib-25442 pylint-6506 pylint-7080 pylint-7114 scikit-learn-11040 scikit-learn-10508 scikit-learn-25747 scikit-learn-25570 requests-2148 sphinx-8801 sphinx-10451 astropy-12907 sympy-22840 sympy-18621 flask-5063 matplotlib-22835 django-16408'.split())
def groups(r):
 g=['all',r['split'],'repo:'+r['iid'].split('__')[0]]
 if r['iid'].split('__')[-1]not in old:g+=['non_named']
 return g
def sign(w,l):
 n=w+l
 return round(min(1,2*sum(math.comb(n,i)for i in range(1+min(w,l)))/2**n),7) if n else None
def score(L):
 C=Counter();Z=defaultdict(Counter)
 for r,p,g in L:
  assert r['iid']==p['iid']==g['iid']; O=set(r['original']);T=set(r['base']);U=set(p['pool']);G=set(g['target']);d=r['victim']
  assert not U&(O|set(r['old_eligible'])) and len(T)==len(O)==10 and len(T-O)<=1
  H=G&T; potential=len(G&(O-{d}))+int(bool(G&U))
  C.update(issues=1,gold=g['n'],covered=len(G),T7=len(H),old=len(G&O),proposals=int(bool(U)),protected_onsite=int(bool(U)and p['protected']),in_pool=len(U&G),
    in_unprotected=int(not p['protected'])*len(U&G),in_active=int(p['act'])*len(U&G),abstain_cap=max(len(H),potential),protected_cap=len(H)if p['protected']else max(len(H),potential))
  choices={a:(O-{d})|{j}if j is not None else T for a,j in p['picks'].items()}
  Q=choices['full'];W=Q&G
  for a,A in choices.items():
   assert len(A)==10 and len(A-O)<=1
   if a in ('minus_matched','rank_matched'):assert O-A==O-Q
   hit=A&G
   Z[a].update(hits=len(hit),active=int(A!=T),gain=len(hit-H),loss=len(H-hit),fork=int(A!=Q),fork_outside_opportunity=int(A!=Q and bool(G&U)),full_gain=len(W-hit),full_loss=len(hit-W),wins=int(len(W)>len(hit)),losses=int(len(W)<len(hit)),single=int(g['n']==1 and len(hit)==1),complete=int(g['n']>1 and len(hit)==g['n']))
 for a,v in Z.items():v['p']=sign(v['wins'],v['losses'])
 return dict(ledger=C,scores=Z)
if __name__=='__main__':
 assert all(sha(f)==s for f,s in json.loads(Path('sealed.json').read_bytes()).items())
 L=list(zip(rows('inputs.jsonl'),rows('t9offers.jsonl'),rows('labels.jsonl')))
 assert len(L)==291
 ans={k:score([x for x in L if k in groups(x[0])])for k in sorted({key for r,p,g in L for key in groups(r)})}
 put('summary.json',dump(ans))
 for k in ('all','non_named','transfer'):
  v=ans[k];print(k,dict(v['ledger']));print([(j,r['hits'],r['active'],r['gain'],r['loss'],r['fork'])for j,r in v['scores'].items()])
