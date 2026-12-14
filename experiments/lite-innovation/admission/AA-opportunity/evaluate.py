"""Only scoring reads 159 gold; no model outputs or patches used."""
from bench import *
def sign(w,l):
 n=w+l
 return None if not n else min(1.,2*sum(math.comb(n,i) for i in range(min(w,l)+1))/2**n)
def evaluate(label):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 f=Path('results/'+label+'.jsonl');sha=filehash(f)
 assert sha==Path('results/'+label+'.sha256').read_text().split()[0]
 goldpath=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(goldpath)==json.loads(Path('digests.json').read_text())[str(goldpath)]
 S=readmap(DATA);G=readmap(goldpath);R=readmap(f);names=list(next(iter(R.values()))['arms'])
 assert len(R)==263 and set(R)=={i for i,s in S.items() if not s['excluded'] and not is_prior(i)}
 offset=Counter()
 for iid,s in S.items():
  g=set(map(tuple,G[iid]['targets']));base=list(map(tuple,s['base']))
  if iid not in R:
   a=old_choices(s)['near']
   if a:base[a['seat']]=tuple(a['key'])
   offset['labels']+=len(g);offset['carry']+=len(g&set(base));continue
  r=R[iid];r['n']=len(g);r['base']=len(g&set(base));r['hits']={};r['potential']={}
  assert set(names)==set(r['arms'])
  for name,a in r['arms'].items():
   selected=base.copy()
   if a:selected[a['seat']]=tuple(a['key'])
   assert len(set(selected))==len(base)
   r['hits'][name]=set(selected)&g
  r['hits']['D']=g&set(base)
  if any(r['pool'].values()):
   pkt=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
   for name,indices in r['pool'].items():
    eligible={tuple(pkt['library'][i]['key']) for i in indices}
    r['potential'][name]=[len(eligible),len(eligible&(g-set(base))),int(bool(eligible&(g-set(base)-r['hits']['near'])))]
 assert offset=={'labels':45,'carry':41}
 def versus(rows,a,b):
  delta=[len(r['hits'][a])-len(r['hits'][b]) for r in rows]
  w=sum(d>0 for d in delta);l=sum(d<0 for d in delta)
  gain=sum(len(r['hits'][a]-r['hits'][b]) for r in rows);harm=sum(len(r['hits'][b]-r['hits'][a]) for r in rows)
  assert sum(delta)==gain-harm
  return dict(added=gain,lost=harm,net=gain-harm,wins=w,losses=l,p=sign(w,l))
 stats={'predictions':sha,'label':label,'groups':{},'removed_warehouse':{},'by_warehouse':{}}
 for group in ('clean','discovery','audit'):
  rows=[r for r in R.values() if group=='clean' or r['split']==group]
  a=stats['groups'][group]=dict(n=len(rows),targets=sum(r['n'] for r in rows),D=sum(r['base'] for r in rows),arms={})
  meta=Counter()
  for r in rows:meta.update(r['meta'])
  a['counts']=dict(sorted(meta.items()));a['opportunity']={}
  for key in sorted({k for r in rows for k in r['potential']}):
   a['opportunity'][key]=list(map(sum,zip(*(r['potential'].get(key,[0,0,0]) for r in rows))))
  for name in names:
   a['arms'][name]=dict(coverage=sum(len(r['hits'][name]) for r in rows),swaps=sum(r['arms'][name] is not None for r in rows),changed_vs_near=sum(one_key(r['arms'][name])!=one_key(r['arms']['near']) for r in rows),changed_vs_full=sum(one_key(r['arms'][name])!=one_key(r['arms']['full']) for r in rows),vs_D=versus(rows,name,'D'),vs_near=versus(rows,name,'near'),full_vs_this=versus(rows,'full',name))
  print(group,a['n'],a['targets'],a['D'],{k:(v['coverage'],v['swaps'],v['changed_vs_full']) for k,v in a['arms'].items()})
  print(a['counts'],a['opportunity'])
 clean=stats['groups']['clean'];assert clean['targets']==276 and clean['D']==195 and clean['arms']['near']['coverage']==clean['arms']['interval']['coverage']==199
 for repo in sorted({r['repo'] for r in R.values()}):
  for excluded in (True,False):
   subset=[r for r in R.values() if (r['repo']!=repo)==excluded]
   g=stats['removed_warehouse' if excluded else 'by_warehouse'][repo]=dict(n=len(subset),targets=sum(r['n'] for r in subset),coverage={k:sum(len(r['hits'][k]) for r in subset) for k in ['D',*names]},full_vs_near=versus(subset,'full','near'))
 stats['descriptive_carry']={'other_targets':45,'other_hits':41,'archive_targets':321,'coverage':{k:v['coverage']+41 for k,v in clean['arms'].items()}}
 print('full',clean['arms']['full'])
 print('leave-out deltas',{repo:v['full_vs_near']['net'] for repo,v in stats['removed_warehouse'].items()})
 Path('results/'+label+'_metrics.json').write_text(json.dumps(stats,indent=1,sort_keys=True)+'\n')
if __name__=='__main__':evaluate(sys.argv[1])
