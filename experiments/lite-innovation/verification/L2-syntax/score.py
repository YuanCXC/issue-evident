"""Recount anonymous packet sizes and tests. No source or network."""
import hashlib,json,math,sys
from collections import Counter
from pathlib import Path
def psign(a,b):
 n=a+b
 return round(min(1.,2*sum(math.comb(n,j) for j in range(min(a,b)+1))/(2**n)),10)
def report(rows,modes,z):
 c=[i for x in rows for i in x['cards']]
 cap=max((max(i['reduction']) for i in c),default=0);assert cap<=64
 size=lambda i,k:i['bytes'][k]
 assert all(len(i['bytes'])==len(modes) and min(i['bytes'])>0 and max(i['bytes'])==i['bytes'][0] and min(i['bytes'][:3])==i['bytes'][2] for i in c)
 assert all(i['bytes']==[i['bytes'][0]]*len(modes) for i in c if i['reason']!='parsed')
 assert all(max(i['bytes'][3:])<=i['bytes'][2] for i in c)
 tab={}
 for k,m in enumerate(modes):
  dif=[size(i,k)-size(i,-1) for i in c]
  diff=[sum(size(i,k)-size(i,-1) for i in x['cards']) for x in rows]
  rr=Counter()
  for d,x in zip(diff,rows):rr[x['repo']]+=d
  a,b=sum(v>0 for v in diff),sum(v<0 for v in diff)
  tab[m]=dict(bytes=sum(size(i,k) for i in c),zlib=z[k],savings_vs_arm=sum(dif),card_smaller=sum(d>0 for d in dif),card_larger=sum(d<0 for d in dif),
   task_smaller=a,task_larger=b,task_ties=len(rows)-a-b,sign_p_task=psign(a,b),
   by_repo=dict(sorted(rr.items())),least_saving_omit_one=min(sum(rr.values())-v for v in rr.values()),
   synthetic=sum(i['static'][k] for i in c),extra_tests=0 if k<3 else sum(i['reduction'][k-3] for i in c))
 return dict(n=len(rows),cards=len(c),tasks_active=sum(bool(x['cards']) for x in rows),statuses=dict(Counter(i['reason'] for i in c)),
  uncharged_visible_bytes=sum(i['uncharged'] for i in c),shared_tests=sum(i['shared'] for i in c),
  extra_tests_max=cap,table=tab,screen=all(tab[m]['savings_vs_arm']>0 for m in modes[:-1]),
  best_comparator=min(modes[:-1],key=lambda m:tab[m]['bytes']))
def main(where,out):
 meta=json.loads((where/'projection.json').read_text());data=(where/'cases.jsonl').read_bytes()
 assert hashlib.sha256(data).hexdigest()==meta['rows_sha256']
 rows=list(map(json.loads,data.splitlines()));assert len({x['id'] for x in rows})==len(rows)==263
 assert Counter(x['split'] for x in rows)=={'discovery':177,'audit':86}
 assert sum(i['n'] for x in rows for i in x['cards'])==3110
 stats={g:report([r for r in rows if g=='all' or r['split']==g],meta['modes'],z) for g,z in meta['zlib'].items()}
 for g,z in stats.items():
  print(g,z['n'],z['screen'],z['best_comparator'],z['cards'],z['statuses'],z['shared_tests'],z['uncharged_visible_bytes'])
  for m,s in z['table'].items():print(m,*(s[f] for f in ('bytes','zlib','savings_vs_arm','card_smaller','card_larger','task_smaller','task_larger','sign_p_task','least_saving_omit_one','synthetic','extra_tests')))
 stats['screen']=stats['discovery']['screen'] and stats['audit']['screen']
 out.write_text(json.dumps(stats,indent=2,sort_keys=True)+'\n')
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
