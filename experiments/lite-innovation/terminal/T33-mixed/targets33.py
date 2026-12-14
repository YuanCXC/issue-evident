"""Post-freeze scorer-only identity projection."""
from io33 import *
def labels(T,L):
 verify('freeze.sha256');verify('sealed.sha256')
 path=T/'observed.b64';assert sha(path.read_bytes())=='8f53d2c6b62cd3b6d17d9750d1c9596500fa010271d679c40c77308c9f979fc5'
 X={r['id']:r for r in get(path)}
 Y=json.loads(check(T/'targets.json','a7de9a143bdd7a8e39d27a696cb560926da2f1c46604be468472fe2e4f73db76'))
 hits={aid(iid(b)):set(json.loads(b)['targets'])for b in check(L,'5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c').splitlines()}
 assert set(hits)==set(Y)==set(X)
 out={}
 for r in get('pool.b64'):
  i=r['id'];k=hits[i];y=Y[i]
  seats=[j for j,h in enumerate(X[i]['d'])if h in k]
  assert len(k)==y['n']and len(seats)==y['hit']
  if r['dev'] and k:assert seats==get('train/'+r['repo']+'.json')[i]
  out[i]=dict(n=len(k),file=y['file'],hit=seats)
 store('targets.json',out)
if __name__=='__main__':
 import sys
 labels(Path(sys.argv[1]),Path(sys.argv[2]))
