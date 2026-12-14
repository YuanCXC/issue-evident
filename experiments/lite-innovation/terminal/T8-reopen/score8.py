"""Only score sealed offers; models not trained on this set of outcomes."""
from t8 import *
import math
from collections import Counter
old=set('django-11001 django-12470 django-11910 django-16041 django-11630 django-13230 django-13315 django-13265 django-11583 django-12284 pytest-5221 pytest-5692 matplotlib-22711 matplotlib-25442 pylint-6506 pylint-7080 pylint-7114 scikit-learn-11040 scikit-learn-10508 scikit-learn-25747 scikit-learn-25570 requests-2148 sphinx-8801 sphinx-10451 astropy-12907 sympy-22840 sympy-18621 flask-5063 matplotlib-22835 django-16408'.split())
def groups(r):
 g=['all',r['split'],'repo:'+r['iid'].split('__')[0]]
 if r['iid'].split('__')[-1]not in old:g+=['non_named']
 return g
def sign(w,l):
 n=w+l
 return round(min(1,2*sum(math.comb(n,i)for i in range(1+min(w,l)))/2**n),7) if n else None
def audit(group,rule,arms):
 C=Counter();A={k:Counter()for k in arms+['T7','D']};marks=Counter()
 for r,q,g in group:
  assert r['iid']==q['iid']==g['iid']
  N=g['n'];G=set(g['target']);O=set(r['original']);T=set(r['base']);V=r['victim'];U=set(q[rule]['pool']);act=q[rule]['actions'];old=set(r['old_eligible'])
  assert not U&(O|old|T) and len(T-O)<=1 and V in O
  assert set(act)<=U and bool(U)==bool(act)
  candidates=({a:(O-{V})|{j} for a,j in zip(arms,act)} if act else {a:T for a in arms})
  assert set(candidates)==set(arms) and all(len(c)==10 and len(c-O)<=1 for c in candidates.values())
  h=G&T;unseen=G-(O|old);delta=int(bool(U&G));Y=candidates[arms[0]]&G
  if act:assert all(O-c=={V} for c in candidates.values())
  fork=candidates[arms[0]]!=candidates[arms[1]]
  C.update(issues=1,marked=int(N>0),gold=N,in_table=len(G),hidden=len(unseen),trigger=int(bool(U)),fork=int(fork),
    outside_target=len(U&G),outside_cases=delta,reachable_in_forks=int(fork and bool(U&G)),old_incoming_lost=len(h-O) if act else 0,
    victim_cost=int(bool(act)and V in G),new_mandatory_cap=len((O-{V})&G)+delta if act else len(h),new_optional_cap=max(len((O-{V})&G)+delta,len(h))if act else len(h))
  for a,c in {**candidates,'D':O,'T7':T}.items():
   got=G&c
   A[a].update(hit=len(got),single=int(N==1 and len(got)==1),complete=int(N>1 and len(got)==N),macro=len(got)/N if N else 0,vs_D_gain=len(got-O),vs_D_loss=len((O-c)&G),vs_T7_gain=len(got-T),vs_T7_loss=len(h-c),treat_fork=int(c!=candidates[arms[0]]),treat_gain=len(Y-got),treat_loss=len(got-Y),wins=int(len(Y)>len(got)),losses=int(len(Y)<len(got)))
 for d in A.values():d['p']=sign(d['wins'],d['losses']);d['macro']=round(d['macro']/max(1,C['marked']),9)
 return dict(ledger=C,scores=A)
def full(label='t8'):
 tools=json.loads(Path('sealed.json').read_bytes())
 assert all(sha(k)==v for k,v in tools.items())
 R=list(zip(rows('inputs.jsonl'),rows('offers.jsonl'),rows('labels.jsonl')))
 assert len(R)==291 and len({r[0]['iid']for r in R})==291
 return {a:{k:audit([r for r in R if k in groups(r[0])],a,arms)for k in sorted({x for r in R for x in groups(r[0])})}for a,arms in {'Q':['quote','minus','title','any','rank'],'S':['state','minus','count','rank']}.items()}
if __name__=='__main__':
 t=full()
 save('summary.json',(dump(t)+'\n').encode())
 for a,b in t.items():
  for k in ('all','transfer','non_named'):
   p=b[k];v=p['scores'];x=next(iter(v.values()))
   print(a,k,dict(p['ledger']),'hits',[(m,y['hit'])for m,y in v.items()],'vs T7',x['vs_T7_gain'],x['vs_T7_loss'])
