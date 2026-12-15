"""SR1: read only the 159 target identities of the allowed development positions, after both locks."""
from pathlib import Path
import hashlib,json,math,sys
from collections import defaultdict,Counter
HERE=Path(__file__).resolve().parent
def check(file):
 for line in (HERE/file).read_text().splitlines():
  h,f=line.split();assert hashlib.sha256((HERE/f).read_bytes()).hexdigest()==h
def signed(w,l):
 n=w+l
 return min(1,2*sum(math.comb(n,i)for i in range(min(w,l)+1))/2**n)if n else None
def run(home,eh):
 assert __debug__
 check('forecast.sha256');check('prediction.sha256')
 sys.path.insert(0,str(HERE))
 import collect as mod
 report=json.loads((HERE/'summary.json').read_bytes())
 assert report['gate_pass'] and report['activated']['issues']>=8 and all(v['issues']>=6 and v['repos']>=2 for v in report['diverging_from_full'].values())
 work=mod.init(home,eh);b=mod.b
 predictions=[json.loads(z)for z in (HERE/'selection.jl').read_bytes().splitlines()]
 assert len(predictions)==len(work)==177
 eligible={i for (i,r),z in zip(work,predictions)if not r['guard']and not z['guard']}
 assert len(eligible)==report['D_rebuilt']==171
 for (i,r),z in zip(work,predictions):
  assert all(r[k]==z[k]for k in ('k','g','guard'))
  if i in eligible:assert len(z['base'])==len(set(z['base']))in(25,26)
 # Pinned blob hash spans the old distribution. The table helper parses only whitelisted lines.
 rel=b.S3+'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 y=b.table(b.blob(b.ROOT/rel,b.PINS[rel]),dict.fromkeys(eligible),lambda x:(x['snapshot_id'],[tuple(v)for v in x['targets']]))
 names=('D','full',*report['diverging_from_full'])
 main=Counter();scores=Counter({k:0 for k in names});activehits=Counter({k:0 for k in names});have=defaultdict(Counter);pairs=defaultdict(Counter)
 for (i,r),z in zip(work,predictions,strict=True):
  if i not in eligible:continue
  pk=mod.ix.load(i);assert y[i][0]==pk['snapshot_id']
  keys=[tuple(c['key'])for c in pk['library'][:len(pk['bound'])]]
  assert set(keys)==set(map(tuple,pk['bound']))and len(keys)==len(set(keys))
  raw=set(y[i][1]);assert len(raw)==len(y[i][1])
  perm=b.hide_order(i,len(keys));targets={perm[j]for j,k in enumerate(keys)if k in raw}
  d=set(z['base']);active=bool(z['edits'])
  main.update(issues=1,targets=len(raw),reachable_194=len(targets),activated=int(active),active_targets=len(raw)if active else 0)
  tables={k:d for k in names}
  if active:
   assert z['seat']>=10 and set(z['edits'])==set(names)-{'D'}
   donor=z['base'][z['seat']]
   for k,v in z['edits'].items():
    assert v not in d
    tables[k]=(d-{donor})|{v}
   pool=set(z['local_full'])
   assert not d&pool and z['edits']['full']in pool
   main.update(active_missed_in_194=len(targets-d),local_pool_possible=len(pool&targets),local_pool_possible_issues=int(bool(pool&targets)),displaced=int(donor in targets),selected_target=int(z['edits']['full']in targets))
  t=tables['full']
  for k,v in tables.items():
   hit=len(v&targets);scores[k]+=hit;have[z['g']][k]+=hit
   if active:activehits[k]+=hit
   if k=='full':continue
   add=len((t-v)&targets);loss=len((v-t)&targets)
   pairs[k].update(distinct=int(t!=v),added=add,lost=loss,net=add-loss,wins=int(add>loss),defeats=int(add<loss),equal_trade=int(add==loss and add>0))
 for k,d in pairs.items():
  assert d['net']==scores['full']-scores[k]
  if k!='D':assert d['distinct']==report['diverging_from_full'][k]['issues']
  rem=[d['net']-x['full']+x[k]for x in have.values()]
  d['omit_min']=min(rem);d['omit_max']=max(rem);d['signed_p']=signed(d['wins'],d['defeats'])
 main['upper_forced_local_only']=scores['D']-main['displaced']+main['local_pool_possible_issues']
 assert main['upper_forced_local_only']>=scores['full']
 return dict(selection_sha=hashlib.sha256((HERE/'selection.jl').read_bytes()).hexdigest(),coverage=scores,activated_coverage=activehits,counts=main,comparisons=pairs,passed=all(v['net']>0 and v['omit_min']>=0 for v in pairs.values()),metric='fixed-width candidate function coverage only',model_calls=0)
if __name__=='__main__':print(json.dumps(run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()),indent=2,sort_keys=True))
