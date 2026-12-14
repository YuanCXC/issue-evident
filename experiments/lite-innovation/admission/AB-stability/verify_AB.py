"""Post-seal independent arithmetic check of cross-repository training denominators and every fitted coefficient."""
from bench import *
from fractions import Fraction
def verify_fit():
 verify('freeze_AB.sha256')
 profiles=json.loads(Path('features_AA.json').read_text())
 fit=json.loads(Path('results/AB_fit.json').read_text())
 forecast=readmap(Path('results/AB.jsonl'))
 assert filehash(Path('results/AB.jsonl'))==Path('results/AB.sha256').read_text().split()[0]
 assert len(profiles)==187 and sum(map(len,profiles.values()))==59046
 assert set(profiles)=={i for i,r in forecast.items() if len(r['arms']['full']['swaps'])==2}
 for a in profiles.values():
  assert len(set(j for j,m in a))==len(a) and all(type(j)==type(m)==int and j>=0 and 0<=m<1024 for j,m in a)
 choose={i for i in profiles if forecast[i]['split']=='discovery'}
 assert len(choose)==129 and all(i not in SKIP and not is_prior(i) for i in choose)
 p=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(p)==json.loads(Path('digests.json').read_text())[str(p)]
 selected={}
 for line in p.open(encoding='utf8'):
  iid=re.match(r'^\s*\{\s*"iid"\s*:\s*"([^"]+)"',line)[1]
  if iid not in choose:continue
  record=json.loads(line)
  packet=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  ix={tuple(item['key']):j for j,item in enumerate(packet['library'][:len(packet['bound'])])}
  mask=dict(profiles[iid]);hits=[mask[ix[tuple(v)]] for v in record['targets'] if tuple(v) in ix and ix[tuple(v)] in mask]
  if hits:selected[iid]=([m for j,m in profiles[iid]],hits)
 fits=0;maxdiff=0
 assert len(fit)==11 and set(fit)=={forecast[i]['repo'] for i in profiles}
 for repo,q in fit.items():
  assert set(q)=={'all'}|{forecast[i]['repo'] for i in selected if forecast[i]['repo']!=repo}
 for repo,drop,d in [(repo,drop,d) for repo,q in fit.items() for drop,d in q.items()]:
  use=sorted(i for i in selected if forecast[i]['repo'] not in (repo,drop))
  assert digest(compact(use))==d['train_digest'] and d['issues']==len(use) and d['positives']==sum(len(selected[i][1]) for i in use)
  for idx in range(10):
   for state in (0,1):
    def mass(field):
     total=Fraction(1,2)
     for i in use:
      flags=selected[i][field]
      total+=Fraction(sum((m>>idx)&1==state for m in flags),len(flags))
     return total/(1+len(use))
    target,base=mass(1),mass(0)
    for tag,value in [('coef',math.log(target/base)),('uniform',math.log(2*target))]:
     delta=abs(d[tag][idx][state]-value);assert delta<1e-10
     fits+=1;maxdiff=max(maxdiff,delta)
 print('development labels restricted to',len(choose),'dual cases; informative cases',len(selected),'targets',sum(len(v[1]) for v in selected.values()))
 counts=[(r['issues'],r['positives']) for family in fit.values() for r in family.values()]
 print('fits',len(counts),'range',min(counts),max(counts),'numbers',fits,'maximum absolute difference',maxdiff)
 original=digest(compact([[i,*[r['arms'][n] for n in ('AA','positive_AA','Q','prior_top')]] for i,r in sorted(forecast.items())]))
 assert original=='2c7b4aa5fdb2559b23a0d61bcda4e99db049d495a80bd2c7954e97a6ce46dd19'
 print('original frozen AA, presence-only, Q and unrestricted Q decisions reproduced:',original)
 stats=Counter()
 for i in profiles:
  r=forecast[i];m=r['meta'];a=r['arms'];sig=m['checks']['AA']
  ok=bool(sig[0] and sig[1])
  assert sig[2]==len(fit[r['repo']]) and sig[0]==(sig[3]==1) and sig[1]==(sig[4]==1)
  assert a['full']==(a['AA'] if ok else a['prior_top'])
  assert a['Q_guard']==(a['AA'] if ok else a['Q'])
  assert a['no_unique']==(a['AA'] if sig[0] else a['prior_top'])
  assert a['no_stability']==(a['AA'] if sig[1] else a['prior_top'])
  stats['stable']+=sig[0];stats['unique']+=sig[1];stats['both']+=ok
  stats['changed']+=int(a['full']!=a['prior_top'])
  stats['both_'+r['split']]+=ok
 print('checked gate counts',dict(stats))
if __name__=='__main__':verify_fit()
