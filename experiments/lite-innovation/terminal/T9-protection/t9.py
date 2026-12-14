"""T9: audit whether a proposed outside witness is already represented."""
import json,hashlib
from collections import defaultdict
from pathlib import Path
def rows(f):return list(map(json.loads,Path(f).read_bytes().splitlines()))
def sha(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def dump(v):return json.dumps(v,sort_keys=True,separators=(',',':'))
def put(f,v):
 p=Path(f);b=(v+'\n').encode()
 if p.exists():assert b==p.read_bytes()
 else:p.write_bytes(b)
def facts(r,j):
 out=set();roles=defaultdict(list)
 for z in r['op']:roles[z['kind']].append(z)
 for k,group in roles.items():
  if len(group)!=2:continue
  a,b=sorted(group,key=lambda m:m['line'])
  if a['line']==b['line']: continue
  u=a['beh'].get(str(j),10**6);v=b['beh'].get(str(j),10**6)
  if v<=5 and v<u:out.add(('role',k))
 for h,kind,alias,branch,cue in r['state']:
  if h!=j:continue
  out.add(('state',kind))
  if cue:out.add(('named',kind))
 return out
def make(r,q):
 assert r['iid']==q['iid'];O=set(r['original']);T=set(r['base']);V=r['victim']
 U=sorted(set(q['S']['actions'][:1]+q['Q']['actions'][:1]))
 assert not set(U)&(O|set(r['old_eligible']))
 keep=T-{V};prior=set().union(*(facts(r,j)for j in keep))
 protected=any(r['pos'][j][2]or min(r['pos'][j][:2])==1 for j in T-O)
 rank=lambda j:(-r['pos'][j][1],-r['pos'][j][0],-j)
 absf=lambda j:(len(facts(r,j)),*rank(j))
 score=lambda j:(len(facts(r,j)-prior),*absf(j))
 full=max(U,key=score,default=None);simple=max(U,key=absf,default=None);ordinary=max(U,key=rank,default=None)
 new=bool(U and facts(r,full)-prior);treat=bool(new and not protected)
 d=dict(iid=r['iid'],protected=protected,pool=U,act=treat,picks={
  'full':full if treat else None,'minus_matched':simple if treat else None,'rank_matched':ordinary if treat else None,
  'no_coverage':simple if not protected else None,'no_protection':full if new else None,
  'abs_all':simple,'T7':None})
 return d,absf(simple) if U else (),rank(ordinary) if U else (),ordinary
def predict():
 R=rows('inputs.jsonl');P=rows('offers.jsonl');X=[make(r,q) for r,q in zip(R,P)]
 assert len(X)==len(R)==len(P)==291
 groups=defaultdict(list)
 for i,(p,a,b,o) in enumerate(X):
  p['picks'].update(abs_quota=None,rank_quota=None)
  if p['pool']and not p['protected']:groups[p['iid'].split('__')[0]].append(i)
 for ix in groups.values():
  n=sum(int(X[i][0]['act']) for i in ix)
  for k,arm in [(1,'abs_quota'),(2,'rank_quota')]:
   order=sorted(ix,key=lambda i:(X[i][k],hashlib.sha256((R[i]['iid']+'T9').encode()).hexdigest()),reverse=True)
   for i in order[:n]:X[i][0]['picks'][arm]=X[i][0]['picks']['abs_all']if k==1 else X[i][3]
   assert sum(int(X[i][0]['picks'][arm]is not None) for i in ix)==n
 out=[p for p,a,b,o in X]
 put('t9offers.jsonl','\n'.join(map(dump,out)))
 put('sealed.json',dump({f:sha(f)for f in ['PLAN.md','inputs.jsonl','offers.jsonl','t9.py','t9offers.jsonl']}))
 print('pool',sum(bool(p['pool'])for p in out),'active',sum(p['act'] for p in out),'fork',sum(p['picks']['full']!=p['picks']['minus_matched']for p in out))
if __name__=='__main__':predict()
