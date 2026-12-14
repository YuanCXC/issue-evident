from extract import *
from collections import defaultdict
def load():
 for line in Path('first.sha256').read_text().splitlines():
  d,f=line.split('  ');assert h(Path(f).read_bytes())==d
 return parse(Path('input.z64'),'ac3ed16be01ed43a4b926be19d1450d978a3b986e9e9926a7d17a75f7f096067')
def vote(r):
 v={a:set(b)-set(r['core'])for a,b in r['votes'].items()}
 near=v['S.full'];two=v['Q.two_near'];prior=v['Q.no_missing']
 candidates=set();full=defaultdict(list);fresh=defaultdict(list);native=defaultdict(list);raw=Counter();seen=set()
 def add(name,family,excl=frozenset(),root=False):
  src=v[name];seen.add(tuple(sorted(src)));raw.update(src);candidates.update(src)
  for t in src:
   native[t].append(family)
   if t not in excl:
    full[t].append(family)
    if not root:fresh[t].append(family)
 add('S.full','near',root=True)
 add('Q.two_near','near',near,True)
 add('Q.no_missing','file',near,True)
 for a in 'ABCDGHI':add(a+'.full','early')
 for a,b in [('J','graph'),('M','graph'),('K','crop'),('N','trace'),('O','cover'),('P','file'),('Q','file')]:
  add(a+'.full',b,near)
 for a in ['R2','T','U','V']:add(a+'.full',a,two)
 for a in ['Y','Z']:add(a+'.full',a,prior)
 def choose(pool,fn):
  if not pool:return None
  return max(pool,key=lambda j:(fn(j),raw[j],r['allids'][j]))
 def rank(j):return (len(set(full[j])),len(full[j]))
 def minusrank(j):return (len(set(native[j])),len(native[j]))
 def family(j):return len(full[j])
 def eligible(j):return len(set(full[j]))>=2 and fresh[j]
 def off(j):return len(set(native[j]))>=2 and any(vv not in ('near','file')for vv in native[j])or (len(set(native[j]))>=2 and j in (v['Q.full']|v['P.full']))
 valid={j for j in candidates if eligible(j)}
 fullpick=choose(valid,rank)
 out=dict(full=fullpick,natural=choose({j for j in candidates if off(j)},minusrank))
 common=fullpick is not None
 for a,f in [('minus',minusrank),('no_group',family),('raw',lambda t:raw[t]),('distinct',lambda t:sum(t in o for o in seen))]:
  out[a]=choose(candidates,f)if common else None
 for a,k in [('S','S.full'),('Q','Q.full'),('AA','AA.full'),('AC','AC.other_default')]:
  out[a]=choose(v[k] or candidates,lambda t:raw[t])if common else None
 assert all(t not in r['core']for t in out.values()if t is not None)
 return dict(iid=r['iid'],picks=out,pool=sorted(candidates),valid=sorted(valid))
def run():
 R=load();P=list(map(vote,R))
 seal('offers.jsonl',(''.join(js(t)+'\n'for t in P)).encode())
 seal('freeze.json',(js({p:h(Path(p).read_bytes())for p in ['PLAN.md','extract.py','first.sha256','input.z64','select_votes.py','offers.jsonl']})+'\n').encode())
 print('pool',sum(bool(r['pool'])for r in P),'valid',sum(bool(r['valid'])for r in P))
 for k in P[0]['picks']:
  f=[r['repo']for r,q in zip(R,P)if q['picks'][k]!=q['picks']['full']]
  print(k,'act',sum(q['picks'][k]is not None for q in P),'diff',len(f),len(set(f)))
if __name__=='__main__':run()
