"""Post-hoc, not an independent test. Exclusion is at the instance level; keep every frozen decision and all training untouched."""
from score import *
from fractions import Fraction
def runcheck():
 Z=resolve(rows('input.jsonl'));L={x['iid']:x for x in rows('labels.jsonl')}
 # First four had already been disclosed in S. The fifth is the explicitly disclosed T13 gain.
 old={'matplotlib-23562','pytest-5413','sympy-13647','sympy-16988','matplotlib-23563'}
 F={r['iid']for r in Z if r['iid'].split('__')[-1]in old}
 assert len(F)==5
 def gain(r,k):
  a=set(r['picks'][k]);b=set(r['picks']['T7']);t=set(L[r['iid']]['gold'])
  return bool((a-b)&t)
 previous=F|{r['iid']for r in Z if any(gain(r,k)for k in ['cell0_native','cell1_native','cell2_native','cell3_native'])}
 out={}
 for name,ban in [('drop_prior_S_T13',F),('drop_all_T13_single_approvals',previous)]:
  U=[r for r in Z if r['iid']not in ban];z,_=evalgroup(U,L)
  a=dict(n=z['n'],targets=z['targets'],hits={k:s['hits']for k,s in z['scores'].items()},actions=z['scores']['full']['swaps'])
  out[name]=a
  print(name,a['n'],a['targets'],a['actions'],{k:a['hits'][k]for k in ('full','T7','minus','mixed','mixed_native')})
 # Every active full action is also an unbudgeted mixed action. Conditional on eligible mixed proposals and
 # group quotas, compute exact probability of retaining all gains if subsampling those proposals uniformly.
 p=Fraction(1,1);q={}
 for repo in sorted({r['repo'] for r in Z}):
  R=[r for r in Z if r['repo']==repo]
  n=t=w=0
  for r in R:
   v=r['picks'];g=set(L[r['iid']]['gold'])
   assert not((set(v['T7'])-set(v['mixed_native']))&g)
   if v['full']!=v['T7']:assert v['full']==v['mixed_native']
   n+=v['mixed_native']!=v['T7'];t+=v['full']!=v['T7'];w+=gain(r,'mixed_native')
  assert w<=t<=n;p*=Fraction(math.comb(n-w,t-w),math.comb(n,t));q[repo]=[n,t,w]
 out['uniform_from_mixed']=dict(per_repo_ntw=q,exact=str(p),prob=float(p));print('Uniform matched subsampling probability:',p,float(p))
 seal('sensitivity.json',dump(out)+'\n')
if __name__=='__main__':runcheck()
