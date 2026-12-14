"""Verify static import results and report aggregate metrics only."""
from graph import *
def verify(root):
 d=Path(root);R=read(d/'cases.jl');G=read(d/'gold.jl');X=read(d/'graph.jl');E=read(d/'expand.jl')
 assert len(R)==263 and set(X)=={i for i in R if R[i]['need']} and len(X)==47
 assert set(E)=={i for i in X if X[i]['short']}
 sets={k:set() for k in next(iter(R.values()))['arms']};n=0
 for i,r in R.items():
  f=G[i]['gold']
  if i in X:
   x=X[i];assert not x['missing']
   ranking=r['rank']
   if i in E:
    e=E[i];ranking=e['rank'];assert ranking[:len(r['rank'])]==r['rank']
   z=calc(r,ranking,x['adj'])
   assert z['old']['imports']==r['extra'] and all(len(a['imports'])==5 for a in z.values())
   if i in E:assert z['old']['frontier']==r['frontier']
   assert z==(E.get(i) or x)['trial'];n+=1
   for k,a in r['arms'].items():
    assert len(set(a+z[k]['imports']))==15
    if f in a+z[k]['imports']:sets[k].add(i)
  else:
   assert all(f in w for w in r['arms'].values())
   for k in sets:sets[k].add(i)
 result=dict(total=len(R),guaranteed=len(R)-n,rebuilt=n,exact_ordered_extra=n,full300=len(E),seats=15,hits={k:len(v) for k,v in sets.items()},paired={})
 for tag in ('main','loro'):
  m=sets[tag+'_P5']
  for c in ['old',tag+'_P5minus',tag+'_fields']:
   result['paired'][tag+'_P5 vs '+c]=dict(gain=len(m-sets[c]),loss=len(sets[c]-m))
 return result
if __name__=='__main__':print(json.dumps(verify(sys.argv[1]),sort_keys=True,indent=2))
