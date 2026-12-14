"""Reconstruct both projected sequences from P125 by comparing actual identities, not positions."""
from bench import *
source=Path(sys.argv[1]);assert filehash(source)=='c1ad43c90e3c882c6c8a066e57f676906a52f620b1932c558e4e02f5cb06dfc3'
initial=readmap(source);projected=json.loads(Path('ranks_R2.json').read_text());count=Counter();diff=0
assert set(projected)=={i for i in initial if not is_prior(i) and i not in SKIP}
for i,views in projected.items():
 p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()))
 keys=list(map(tuple,p['bound']));L=[tuple(k['key']) for k in p['library'][:len(keys)]]
 diff+=sum(a!=b for a,b in zip(keys,L))
 for nm in ('A','B'):
  raw=initial[i]['cand'][nm];a=views[nm]
  assert len(a)==len(raw)
  for pos,(j,h) in enumerate(a):
   k=(raw[pos]['path'],raw[pos]['qname'])
   assert j==-1 and k not in L or 0<=j<len(L) and L[j]==k
   assert h==int(all(v['path']!=k[0] for v in raw[:pos]))
   count[nm]+=1
print('verified projections',len(projected),dict(count),'different ordinal positions',diff)
