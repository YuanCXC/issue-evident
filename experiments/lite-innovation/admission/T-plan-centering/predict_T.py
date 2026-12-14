"""Counterfactual paired planning: exact centered overlap with within-length marginals fixed."""
from predict_Q import *
from fractions import Fraction
ARMS=('full','two_near','two_interval','uncentered','decorrelated','unpaired','behavior','one_hop','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 fallback=ref['two_near'];names={'two_near':fallback,'two_interval':ref['two_interval'],'Q':ref['full'],'prior_top':ref['no_missing']}
 # Keep the plan-length strata separate; rotate the behavior plans under the same support cardinality.
 bins=defaultdict(list)
 for plan in x.p['plans']:
  a=plan['arms']
  def unseen(n):return {x.keys[j] for j in a[n]['cards'] if x.keys[j] in x.rank}-x.seen-{first['full']}
  bins[len(plan['options'])].append((unseen('one_hop'),unseen('behavior')))
 positive=Counter();shifted=Counter();expected=Counter();mA=Counter();mB=Counter()
 for group in bins.values():
  n=len(group);A=Counter();B=Counter()
  for j,(a,b) in enumerate(group):
   A.update(a);B.update(b)
   positive.update(a&b)
   shifted.update(a&group[(j+1)%n][1])
  mA.update(A);mB.update(B)
  for k in A.keys()&B.keys():expected[k]+=Fraction(A[k]*B[k],n)
 opt={}
 for k in sorted(mA.keys()|mB.keys(),key=x.rank.__getitem__):
  f=x.feasible(k)
  if not f:continue
  opt[k]=(positive[k]-expected[k],positive[k],shifted[k]-expected[k],expected[k],mB[k],mA[k],x.info(f[2]),-x.rank[k])
 stats={};pick={}
 for n,arm in enumerate(('full','uncentered','decorrelated','unpaired','behavior','one_hop')):
  valid=[k for k,v in opt.items() if v[n]>0]
  names[arm]=max(valid,key=lambda k:(opt[k][n],*opt[k][-2:])) if valid else fallback
  stats[arm]=len(valid);pick[arm]=int(bool(valid))
  if n==0:pool=sorted(x.rank[k] for k in valid)
 return names,{'pool':pool,'plan_count':len(x.p['plans']),'opportunities':stats,'active':pick}
if __name__=='__main__':run_label('T',decide,ARMS)
