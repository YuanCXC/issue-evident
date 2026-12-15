"""BR1 support-only replay. Does not use file relevance labels."""
from collections import Counter,defaultdict
from pathlib import Path
import json,sys
DIRECT=['no_use','any_use','no_lineage']
ARMS=['full',*DIRECT,'bound_call','signature','import','bm','original']
def choices(x):
 n=x['n'];sizes=x['sizes'];a=defaultdict(lambda:defaultdict(set))
 assert 10<=n<=50 and all(t>=1 for t in sizes)
 for q,j in x['compatible']:
  assert 0<=q<len(sizes)and 0<=j<10 and [q,j]in x['named']
  a['signature'][j].update((q,b)for b in range(sizes[q]))
 for j,r in x['imports']:
  assert 0<=j<10 and 0<=r<n and j!=r
  a['import'][r].add(j)
 for q,j,r,any_read,marks in x['paths']:
  assert 0<=q<len(sizes)and 0<=j<10 and 0<=r<n and j!=r
  assert [q,j,r] in x['links'] and [q,j]in x['compatible']
  a['bound_call'][r].update((q,b)for b in range(sizes[q]))
  for b,read,changed in marks:
   assert -1<=b<sizes[q] and read<=any_read and all(v in(0,1)for v in (read,any_read,changed))
   a['forwarded'][r].add(q)
   if read:a['no_lineage'][r].update((q,t)for t in range(sizes[q]))
   if b<0:continue
   a['no_use'][r].add((q,b))
   if any_read:a['any_use'][r].add((q,b))
   if read:
    a['full'][r].add((q,b))
    if changed:a['renamed'][r].add((q,b))
 assert a['full'].keys()<=a['any_use'].keys()<=a['no_use'].keys()<=a['forwarded'].keys()<=a['bound_call'].keys()
 assert a['full'].keys()<=a['no_lineage'].keys()
 winners={k:min(a[k],key=lambda r:(-len(a[k][r]),r),default=0) for k in ARMS}
 assert len(x['bm'])==n
 winners['bm']=max(range(n),key=lambda r:x['bm'][r])
 return a,winners
def verify(rows):
 assert len(rows)==177 and [x['idx']for x in rows]==list(range(177))
 counts=Counter();repos=defaultdict(set);tot=Counter()
 def add(key,x,t=1):
  if t:counts[key]+=1;repos[key].add(x['group'])
 def brief(k):return [counts[k],len(repos[k])]
 by_arm=Counter();open_arm=Counter();moves=Counter();by_opp=Counter()
 strata=['example','named','compatible','links','bound_call','forwarded','no_use','any_use','no_lineage','full','renamed']
 for x in rows:
  if x['guard']:add(x['guard'],x);continue
  add('eligible',x)
  if not x['sizes']:continue
  tot['examples']+=len(x['sizes']);tot.update(x['stats'])
  add('example',x)
  for k in ('named','compatible','links'):
   add(k,x,x[k]);tot[k]+=len(x[k])
  a,w=choices(x)
  for k in strata[4:]:
   add(k,x,a[k]);add('two_'+k,x,len(a[k])>=2);tot[k]+=len(a[k])
  active=bool(a['full'])
  for k in ARMS:
   if w[k]!=0:open_arm[k]+=1
   if not active:continue
   if w[k]!=0:by_arm[k]+=1
   if w[k]>=10:moves[k]+=1
   # Equal activation. A changed file is not independent evidence if the ablation just abstained.
   if w[k]!=w['full']:
    add(k+'_diff',x)
    if k in DIRECT and a[k] and w[k]in a[k]and w['full']in a[k]:add(k+'_true',x)
    if (w[k]if w[k]>=10 else None)!=(w['full']if w['full']>=10 else None):by_opp[k]+=1
 assert counts['prior']==6
 direct={k:brief(k+'_true') for k in DIRECT}
 passed=by_arm['full']>=8 and all(v[0]>=6 and v[1]>=2 for v in direct.values())
 return dict(positions=len(rows),eligible=brief('eligible'),previous_guard=brief('prior'),extra_guard=brief('additional'),
   stage_issues_repos={k:brief(k)for k in strata},two_destinations={k:brief('two_'+k)for k in strata[4:]},
   stage_counts=dict(tot),paired_forks=direct,gate=passed,
   effects={k:dict(matched_first_change=by_arm[k],matched_set_change=moves[k],unrestricted_first_change=open_arm[k],first_differences_vs_full=brief(k+'_diff'),set_differences_vs_full=by_opp[k])for k in ARMS})
if __name__=='__main__':
 assert __debug__
 rows=[json.loads(s)for s in (Path(__file__).resolve().parent/'rows.jl').read_text().splitlines()]
 print(json.dumps(verify(rows),sort_keys=True,indent=2))
