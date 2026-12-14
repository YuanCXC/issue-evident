"""Supplemental, post hoc diagnostic for the pre-listed alternative default. Never rewrites predictions."""
from verify_AC import *
from evaluate import sign
def read_outcomes():
 path=Path('results/AC.jsonl');assert filehash(path)=='1e5dc94ed33b1e39d41b0309914cece173d74141c23d339d713a888014294c9e'
 r=readmap(path)
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 gold=readmap(lab);pre=readmap(DATA);extra=readmap(P200)
 for i,row in r.items():
  p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()));lib=[tuple(c['key']) for c in p['library']+extra[i]['extra']]
  base=list(map(tuple,pre[i]['base']));truth=set(map(tuple,gold[i]['targets']))
  a=row['arms'];m=row['meta'];eligible=m['eligible']
  observed=bool(m['active']['full'])
  assert a['other_default']==a['always_pair' if observed else 'AA']
  h={'D':truth&set(base)}
  for key,v in a.items():
   t=base.copy()
   for pos,j in v['swaps']:t[pos]=lib[j]
   h[key]=truth&set(t)
  # These alternatives reuse the existing selected tables; they were not in the original forecast.
  h['posthoc_reverse']=h['always_pair' if eligible and not observed else 'AA']
  h['posthoc_quota']=h['always_pair' if m['active']['quota'] else 'AA']
  h['posthoc_switch_Q']=h['prior_top' if observed else 'AA']
  row['hits']=h
 return r
def test_alt():
 r=read_outcomes();g='other_default';base='AA'
 def comp(rows,key):
  delta=[len(x['hits'][g])-len(x['hits'][key]) for x in rows]
  wins=sum(d>0 for d in delta);losses=sum(d<0 for d in delta)
  return dict(add=sum(len(x['hits'][g]-x['hits'][key]) for x in rows),lost=sum(len(x['hits'][key]-x['hits'][g]) for x in rows),net=sum(delta),wins=wins,losses=losses,p=sign(wins,losses))
 summary={};diets=defaultdict(list);repos={}
 for split in ('clean','discovery','audit'):
  group=[v for v in r.values() if split=='clean' or v['split']==split]
  s=summary[split]={'count':len(group),'act':sum(t['meta']['active']['full'] for t in group),
        'comparisons':{k:comp(group,k) for k in group[0]['hits']},
        'covered':{k:sum(len(v['hits'][k]) for v in group) for k in group[0]['hits']}}
 for row in r.values():
  if not row['meta']['eligible']:continue
  delta=len(row['hits']['always_pair'])-len(row['hits'][base])
  diets[row['repo']].append((delta,row['meta']['active']['full']))
 for repo in sorted({t['repo'] for t in r.values()}):
  rows=[t for t in r.values() if t['repo']!=repo]
  repos[repo]={k:comp(rows,k)['net'] for k in ('AA','prior_top','Q','two_near','two_interval')}
 pop=[v for rows in diets.values() for v,t in rows];count=summary['clean']['act']
 dist=allocation(pop,count);obs=summary['clean']['comparisons'][base]['net']
 strat={0:Fraction(1)}
 for rows in diets.values():
  d=allocation([v for v,t in rows],sum(t for v,t in rows));cross=Counter()
  for a,p in strat.items():
   for b,q in d.items():cross[a+b]+=p*q
  strat=cross
 probs={}
 for tag,d in [('same_count',dist),('same_counts_per_repository',strat)]:
  assert sum(d.values())==1
  probs[tag]=round(float(sum(v for k,v in d.items() if k>=obs)),9)
 # Matched post-hoc challenge: same 59 switches, keep S as first and take all of Q-unrestricted instead of pairing.
 costs=Counter()
 for row in r.values():
  h=row['hits'];a=row['arms'];joint=a['other_default'];simple=a['prior_top' if row['meta']['active']['full'] else 'AA']
  costs['joint_tokens']+=joint['tokens'];costs['switch_tokens']+=simple['tokens']
  costs['different_prompt']+=int(joint['hash']!=simple['hash'])
  costs['joint_more']+=int(joint['tokens']>simple['tokens']);costs['joint_less']+=int(joint['tokens']<simple['tokens'])
  costs['different_hits']+=int(h['posthoc_switch_Q']!=h['other_default'])
 assert costs['different_hits']==0 and costs['different_prompt']==59
 exact={}
 for arm in ['always_pair','prior_top']:
  exact[arm]={}
  for by in [(),('repo',),('split',),('repo','split')]:
   strata=defaultdict(list)
   for row in r.values():
    if not row['meta']['eligible']:continue
    h=row['hits'];strata[tuple(row[k] for k in by)].append((len(h[arm])-len(h['AA']),row['meta']['active']['full']))
   obs=sum(delta*active for rows in strata.values() for delta,active in rows)
   refdist={0:Fraction(1)}
   for rows in strata.values():
    part=allocation([v for v,t in rows],sum(t for v,t in rows));cross=Counter()
    for a,p in refdist.items():
     for b,q in part.items():cross[a+b]+=p*q
    refdist=cross
   assert sum(refdist.values())==1
   exact[arm]['_'.join(by) or 'overall']=str(sum(v for k,v in refdist.items() if k>=obs))
 print('matched challenge costs',dict(costs),'allocation tail sizes',exact)
 data=dict(matched_costs=costs,conditional_reference=exact,descriptive=summary,allocation_null=probs,eligible_effects_vs_AA=Counter(pop),deleted_repo_net=repos)
 print('other_default observed',summary['clean']['comparisons'])
 print('descriptive same-size allocation reference',probs,'pairing effects',dict(Counter(pop)))
 print('leave-one-out',repos)
 Path('results/AC_other.json').write_text(json.dumps(data,indent=1,sort_keys=True)+'\n')
if __name__=='__main__':test_alt()
