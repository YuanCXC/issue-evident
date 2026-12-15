from pathlib import Path
from collections import Counter
import json,hashlib
p=Path(__file__).resolve().parent
for line in (p/'SHA256SUMS').read_text().splitlines():
 digest,filename=line.split('  ',1)
 assert hashlib.sha256((p/filename).read_bytes()).hexdigest()==digest
for name in ('PC1','PC2','PC3'):
 x=json.loads((p/name/'anon.json').read_bytes());ts=x['traces'];s=x['summary']
 assert len(ts)==177 and list(range(177))==[t['t'] for t in ts]
 assert not s['model_calls'] and not s['gate']
 status=Counter(t['status'] for t in ts)
 assert status['protected']==6
 if name=='PC3':
  assert status==s['status'] and status['reviewed']==68
  rows=[t for t in ts if t['status']=='reviewed']
  assert sum(t['options'] for t in rows)==377 and sum(t['routes'] for t in rows)==8537
  assert all(t['routes']==t['options']+t['options']*(t['options']-1)+t['options']*(t['options']-1)*(t['options']-2) for t in rows)
  q=[t for t in rows if sum(map(bool,t['arms']['full']))>=2]
  assert len(q)==23 and len(set(t['g'] for t in q))==5
  assert all(t['arms']['full']==t['arms']['singletons'] for t in rows)
  assert {a:sum(t['arms'][a]!=t['arms']['full'] for t in rows) for a in s['differences']}==s['differences']
  for a,v in s['announced'].items():
   assert sum(sum(map(bool,t['arms'][a])) for t in rows)==v
   bad=sum(t['invalid'].get(a,0) for t in rows)
   assert bad==s['violations'].get(a,0)
   assert v-bad==sum(t['verified'].get(a,0) for t in rows)==s['valid'][a]==83
  assert min(s['differences'].values())<4
 else:
  r=[t for t in ts if 'stats' in t];q=[t for t in r if t['status']=='active']
  assert len(r)==129 and status['path_or_symbol_guard']==42
  assert sum(t['N'] for t in r)==3354 and sum(t['L'] for t in r)==28089
  assert {k:sum(t[k] for t in r) for k in ('D','compact')}==s['costs_reviewed']
  for t in q:
   assert len(set(t['actual'].values()))==1 and max(t['compact'],max(t['actual'].values()))<=t['D']
   z=t['positions'] if name=='PC1' else t['ops']
   for k,x in z.items():
    for m,y in z.items():assert (x==y)==(t['prompt_class'][k]==t['prompt_class'][m])
  assert all(sum(t[k] if k in ('D','compact') else t['actual'][k] for t in q)==v for k,v in s['costs_active'].items())
  assert {k:sum(t['prompt_class'][k]!=t['prompt_class']['full'] for t in q) for k in s['different']}==s['different']
  assert min(s['different'].values())<4
  if name=='PC1':
   assert len(q)==1 and q[0]['pools']==[1,1,1,1] and q[0]['actual']['full']==3557
   c=Counter()
   for t in r:c.update(t['stats'])
   assert c==s['plans'] and sum(c['single_'+a] for a in ('flow','handoff','guard'))==42
   assert c['no_connected_visible_partner']==41
  else:
   assert len(q)==29 and len(set(t['g'] for t in q))==6 and s['different']['no_debt']==2
   assert sum(2+len(set(t['prompt_class'].values())) for t in q)==184
   assert len(q)*9==261
 print(name,'anonymous accounting, opportunity and rejection: PASS')
