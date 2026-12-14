"""Check exact hashes and a post-score same-count allocation null, not a multiplicity-adjusted test."""
from project_AC import *
from fractions import Fraction
def allocation(pop,k):
 total=math.comb(len(pop),k);c=Counter(pop);assert set(c)<={-1,0,1}
 dist=Counter()
 for p in range(min(k,c[1])+1):
  for n in range(min(k-p,c[-1])+1):
   rest=k-p-n
   if rest>c[0]:continue
   mass=math.comb(c[1],p)*math.comb(c[-1],n)*math.comb(c[0],rest)
   dist[p-n]+=Fraction(mass,total)
 assert sum(dist.values())==1
 return dist
def test():
 verify('freeze_AC.sha256');path=Path('results/AC.jsonl')
 assert filehash(path)==Path('results/AC.sha256').read_text().split()[0]
 r=readmap(path);par={i:{'arms':{**q['arms'],'full':q['arms']['AA']}} for i,q in r.items()}
 assert extract(par)==json.loads(Path('actions_AC.json').read_text())
 # Frozen AA serialized object fields as swaps, hash, tokens. AC stores the exact same values in swaps, tokens, hash order.
 for item in par.values():
  for label in BASE_ARMS:
   q=item['arms'][label]
   item['arms'][label]={name:q[name] for name in ('swaps','hash','tokens')}
 assert seal(par)==Path('parent_AC.sha256').read_text().strip()
 print('seven frozen arms reproduced including their prompt hashes and costs')
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 gold=readmap(lab);pre=readmap(DATA);extra=readmap(P200)
 diets=defaultdict(list);counter=Counter();events=Counter()
 for i,row in r.items():
  a,m=row['arms'],row['meta']
  if not m['eligible']:
   assert a['always_pair']==a['prior_top']==a['full'];continue
  p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()));lib=[tuple(c['key']) for c in p['library']+extra[i]['extra']]
  base=list(map(tuple,pre[i]['base']));truth=set(map(tuple,gold[i]['targets']))
  def incoming(n):return [lib[j] for pos,j in a[n]['swaps']]
  def hit(n):
   out=base.copy()
   for k,j in a[n]['swaps']:out[k]=lib[j]
   return len(set(out)&truth)
  assert set(incoming('always_pair'))=={incoming('AA')[1],incoming('prior_top')[1]}
  change=int(incoming('near')!=incoming('interval'))
  assert m['active']['full']==change
  assert a['full']==a['always_pair' if change else 'prior_top']
  amount=hit('always_pair')-hit('prior_top');assert amount in (-1,0,1)
  diets[row['repo']].append((amount,change));counter[amount]+=1
  events['quota']+=int(a['quota']!=a['prior_top']);events['actual']+=change;events['gain']+=amount*change
 assert events['quota']==events['actual']
 print('feasible changes vs unrestricted Q',dict(counter),'gate and size-matched quota',dict(events))
 pop=[v for rows in diets.values() for v,t in rows]
 dist=allocation(pop,events['actual']);obs=events['gain']
 strat={0:Fraction(1)}
 for rows in diets.values():
  d=allocation([v for v,t in rows],sum(t for v,t in rows));cross=Counter()
  for a,p in strat.items():
   for b,q in d.items():cross[a+b]+=p*q
  strat=cross
 for t,d in [('same_count',dist),('same_counts_per_repository',strat)]:
  assert sum(d.values())==1
  print(t,'descriptive Pr(net >= observed)',round(float(sum(v for k,v in d.items() if k>=obs)),8))
if __name__=='__main__':test()
