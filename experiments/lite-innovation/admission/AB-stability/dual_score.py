from bench import *
from evaluate import sign
def assess(label):
 verify('freeze_'+label+'.sha256');assert filehash(DATA)==PREV
 f=Path('results/'+label+'.jsonl');sha=filehash(f);assert sha==Path('results/'+label+'.sha256').read_text().split()[0]
 p=Path('results/P.jsonl');assert filehash(p)=='a6f11bfc622c95dd835bd7594d4a1298aab53cb73227bafac81b4c4ca573d949'
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 S=readmap(DATA);R=readmap(f);P=readmap(p);G=readmap(lab)
 assert S.keys()==G.keys() and set(P)==set(R) and len(R)==263
 names=list(next(iter(R.values()))['arms']);qnames=['D']+names;dev=set()
 for iid,r in R.items():
  s=S[iid];gold=set(map(tuple,G[iid]['targets']));base=list(map(tuple,s['base']))
  r['n']=len(gold);r['hits']={'D':gold&set(base)}
  packet=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  keys=[tuple(j['key']) for j in packet['library']]
  d=readmap_cache()
  keys.extend(tuple(j['key']) for j in d[iid]['extra'])
  for arm,g in r['arms'].items():
   table=base.copy()
   for n,j in g['swaps']:table[n]=keys[j]
   assert len(set(table))==s['width'];r['hits'][arm]=gold&set(table)
  prior=base.copy();first=P[iid]['arms']['first_missing']
  if first:prior[first['seat']]=tuple(first['key'])
  if (gold&set(prior))-r['hits']['near']:dev.add(iid)
  r['potential']=len({keys[j] for j in r['meta'].get('pool',[]) }&gold-r['hits']['near'])
 assert len(dev)==2 and all(R[i]['split']=='discovery' for i in dev)
 def comp(rows,a,b):
  gains=sum(len(r['hits'][a]-r['hits'][b]) for r in rows)
  harms=sum(len(r['hits'][b]-r['hits'][a]) for r in rows)
  diff=[len(r['hits'][a])-len(r['hits'][b]) for r in rows]
  w=sum(d>0 for d in diff);l=sum(d<0 for d in diff)
  assert gains-harms==sum(diff)
  return dict(added=gains,lost=harms,net=gains-harms,wins=w,losses=l,p=sign(w,l))
 out={'forecast_sha256':sha,'groups':{},'delete_one_repository':{},'by_repository':{}}
 for name in ['clean','discovery','audit','without_P_gains','discovery_without_P_gains','P_gains_only']:
  rows=[r for iid,r in R.items() if name=='clean' or r['split']==name or name=='without_P_gains' and iid not in dev or name=='discovery_without_P_gains' and iid not in dev and r['split']=='discovery' or name=='P_gains_only' and iid in dev]
  group=out['groups'][name]={'n':len(rows),'targets':sum(r['n'] for r in rows),'two':sum(len(r['arms']['full']['swaps'])==2 for r in rows),'potential':sum(r['potential'] for r in rows),'arms':{}}
  for a in qnames:
   group['arms'][a]=dict(covered=sum(len(r['hits'][a]) for r in rows),vs_near=comp(rows,a,'near'),full_vs_this=comp(rows,'full',a),vs_original=comp(rows,a,'D'),different_vs_full=None if a=='D' else sum(r['arms'][a]['swaps']!=r['arms']['full']['swaps'] for r in rows))
  print(name,group['n'],group['targets'],group['two'],group['potential'],{k:(v['covered'],v['different_vs_full']) for k,v in group['arms'].items()})
 clean=out['groups']['clean'];assert clean['targets']==276 and clean['arms']['near']['covered']==clean['arms']['interval']['covered']==199 and clean['arms']['D']['covered']==195
 for repo in sorted({r['repo'] for r in R.values()}):
  for tag in ['delete_one_repository','by_repository']:
   rows=[r for r in R.values() if (r['repo']==repo)==(tag=='by_repository')]
   out[tag][repo]={'n':len(rows),'targets':sum(r['n'] for r in rows),'covered':{a:sum(len(r['hits'][a]) for r in rows) for a in qnames},'full_vs_two_near':comp(rows,'full','two_near'),'full_vs_two_interval':comp(rows,'full','two_interval')}
 out['carried_archive']={a:41+clean['arms'][a]['covered'] for a in qnames}
 print('comparisons', {a:v['full_vs_this'] for a,v in clean['arms'].items()});print('leave-out vs two_near', {k:v['full_vs_two_near']['net'] for k,v in out['delete_one_repository'].items()})
 Path('results/'+label+'_metrics.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
def readmap_cache():
 if not hasattr(readmap_cache,'data'):readmap_cache.data=readmap(P200)
 return readmap_cache.data
if __name__=='__main__':assess(sys.argv[1])
