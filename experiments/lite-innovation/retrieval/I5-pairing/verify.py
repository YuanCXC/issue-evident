"""Independently score the 177 replacement deltas from 194 primary card identities."""
from pathlib import Path
import json,sys,gzip,hashlib,re
from collections import Counter
def sha(b):return hashlib.sha256(b).hexdigest()
def read(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def check(R,P,G):
 M=json.load(open('I5-summary.json'));data=read('decisions.jl');rank=read(R/'pool.jl')
 assert sha(Path('decisions.jl').read_bytes())==M['lock']['digest']
 assert set(data)=={i for i in read(R/'cross.jl') if rank[i]['split']=='discovery'} and len(data)==177
 truth={}
 for b in G.open('rb'):
  i=re.search(br'"iid"\s*:\s*"([^"]+)"',b).group(1).decode()
  if i in data:truth[i]=set(map(tuple,json.loads(b)['targets']))
 q=Counter();total=Counter();wins=Counter();losses=Counter();diff=Counter()
 for i,r in data.items():
  pkt=json.load(gzip.open(P/(i+'.json.gz')));B={tuple(z['key']) for z in pkt['library'][:len(pkt['bound'])]};s=r['donor'];v=r['I5'];A=v['arms'];g=truth[i]
  assert len(B)==len(pkt['bound']);q.update(dict(cases=1,targets=len(g),active=int(bool(A['full']))))
  init=len(B&g);h={'original':init}
  for k in g-B:
   f=sha(json.dumps(k,separators=(',',':')).encode())[:32];q['raw']+=f in v['raw'];q['line']+=f in v['line']
  for a,c in A.items():
   h[a]=init;diff[a]+=c!=A['full']
   if not c:assert not A['full'];continue
   old=pkt['library'][s['slot']];k=tuple(c['key']);before=tuple(old['key']);assert old['id']==s['id']==c['id'] and k not in B and before in B
   assert len(old['source_lines'])>=len(c['source_lines']) and old['tokens']>=c['tokens']
   h[a]+=(k in g)-(before in g)
  total.update(h)
  for a,x in h.items():wins[a]+=h['full']>x;losses[a]+=h['full']<x
 assert total==M['hits'] and q['active']==M['lock']['totals']['active'] and diff==M['lock']['different']
 for a in total:assert wins[a]==M['pairs'][a]['wins'] and losses[a]==M['pairs'][a]['losses']
 for k in ('raw','line','targets'):assert q[k]==M['diagnostic'][k]
 return dict(sizes=dict(q),hits=dict(total),wins=dict(wins),losses=dict(losses),different=dict(diff))
if __name__=='__main__':print(json.dumps(check(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
