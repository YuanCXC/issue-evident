"""Independent arithmetic: compare exact selected cards, then count maximum target gains per second-slot pool."""
from union import *
def verify(paths):
 R,S,G,D,digs,folder,root=read_all(paths);wanted=json.loads((Path(__file__).with_name('union.json')).read_text())
 check=defaultdict(Counter)
 for iid,s in S.items():
  if iid not in R['Q']:continue
  r=R['Q'][iid];gold=set(map(tuple,G[iid]['targets']))
  p=json.loads(gzip.decompress((folder/'194-s3-behavior-evidence-planning/20261206-bound-verified/packets'/(iid+'.json.gz')).read_bytes()))
  lib=[tuple(c['key']) for c in p['library']+D[iid]['extra']]
  table=list(map(tuple,s['base']));dual=len(r['arms']['full']['swaps'])==2
  vals=Counter(dual=int(dual),n=1,targets=len(gold));near=table.copy()
  for n,j in r['arms']['near']['swaps']:near[n]=lib[j]
  before=len(gold&set(near));vals['near']=before
  max_any=before;max_pool=before;max_multi=before
  if dual:
   allin=set();twos=set();sources=defaultdict(set)
   for method in ORDER:
    item=R[method][iid]
    for a in item['arms'].values():
     if len(a['swaps'])!=2:continue
     temp=table.copy()
     for n,j in a['swaps']:temp[n]=lib[j];allin.add(lib[j])
     twos.add(temp[n]);max_any=max(max_any,sum(t in gold for t in temp))
    m=item['meta']
    seq=m['pools'].values() if method in ('U','V') else [m['A_pool'] if method=='R2' else m['pool']]
    for ls in seq:
     for j in ls:sources[lib[j]].add(method)
   vals['distinct_second']=len(twos);vals['distinct_selected']=len(allin)
   vals['novel_selected']=len((allin-set(near))&gold)
   slot=r['arms']['full']['swaps'][1][0]
   for k,tags in sources.items():
    t=near.copy();t[slot]=k;assert len(set(t))==len(t)
    score=sum(item in gold for item in t)
    max_pool=max(max_pool,score)
    if len(tags)>=2:max_multi=max(max_multi,score)
    for name,ok in [('pool',True),('two_groups',len(tags)>=2),('noQ_two',len(tags-{'Q'})>=2)]:
     if ok:
      vals['n_'+name]+=1;vals['extra_'+name]+=int(k in gold and k not in near)
  vals['best_arm']=max_any;vals['upper_pool']=max_pool;vals['upper_two_groups']=max_multi;vals['plus_arms_pool']=max(max_any,max_pool)
  for split in (r['split'],'clean'):check[split].update(vals)
 for split,totals in check.items():
  for key,val in totals.items():assert wanted[split][key]==val,(split,key,val)
 print('verified',len(check),'groups across',sum(len(a) for a in check.values()),'independent totals')
if __name__=='__main__':verify([Path(x) for x in sys.argv[1:]])
