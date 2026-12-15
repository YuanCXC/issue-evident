"""Independent anonymous replay of the prelocked SR1 queue and its abstention criteria."""
from pathlib import Path
from collections import Counter
import hashlib,json
here=Path(__file__).resolve().parent
raw=(here/'rows.jl').read_bytes()
allrows=[json.loads(z)for z in raw.splitlines()]
assert __debug__ and len(allrows)==177 and [r['k']for r in allrows]==list(range(177))
assert sum(r['guard']=='rd1'for r in allrows)==6
rows=[r for r in allrows if not r['guard']]
branches=('pending','text','read','anyarg','lex','whole','near')
for r in allrows:
 if r['guard']:
  assert set(r)=={'k','g','guard'}
  continue
 z=r['pool'];cap=r['bounds'];n=len(z)
 assert r['width']in(25,26)
 if not cap:
  assert not z and not r['pick']and not r['stats'];continue
 assert len(cap)==4 and n==r['stats'].get('verified',0)
 assert sum(a[5]is not None for a in z)==r['stats'].get('metered',0)
 assert sorted(a[3]for a in z)==list(range(n))
 assert [a[1]for a in z]==sorted((a[1]for a in z),reverse=True)
 for flags,lex,whole,near,cost,pt in z:
  assert len(cost)==3 and all(0<x<=limit for x,limit in zip(cost,cap))
  assert not set(flags)-{'formal','pending','text','read','anyarg','full'}
  assert not flags or 'formal'in flags
  assert set(flags)<={'formal'} or 'pending'in flags
  if 'full'in flags:assert set(flags)=={'formal','pending','text','read','anyarg','full'}
 def first(mode):
  seq=list(range(n))
  if mode=='near':seq.sort(key=lambda j:z[j][3])
  elif mode=='whole':seq.sort(key=lambda j:-z[j][2])
  elif mode!='lex':seq=[j for j in seq if mode in z[j][0]]
  for j in seq:
   v=z[j][5];assert v is not None and v>0
   if v<=cap[-1]:return j
  return None
 choice=first('full')
 if choice is None:assert not r['pick'];continue
 assert r['pick']=={k:first(k)for k in ('full',*branches)}
 assert all(v is not None for v in r['pick'].values())
 for k in branches[:4]:assert r['pick'][k]<=choice
active=[r for r in rows if r['pick']]
def tallies(seq):
 return dict(issues=len(seq),repos=len({r['g'] for r in seq}))
def evidence(k):
 items=[r for r in rows if any(k in c[0]for c in r['pool'])]
 return {**tallies(items),'candidates':sum(k in c[0]for r in items for c in r['pool']),'two_or_more_issues':sum(sum(k in c[0]for c in r['pool'])>=2 for r in items)}
def divergent(k):
 return tallies([r for r in active if r['pick'][k]!=r['pick']['full']])
def spend(k):
 vals=[]
 for r in active:
  c=r['pool'][r['pick'][k]]
  vals.append(c[4]+[c[5]])
 return [sum(a) for a in zip(*vals)]
comp={k:divergent(k)for k in branches}
gate=len(active)>=8 and all(v['issues']>=6 and v['repos']>=2 for v in comp.values())
summary=dict(sha256=hashlib.sha256(raw).hexdigest(),scope=Counter(r['guard']or'allowed'for r in allrows),D_rebuilt=len(rows),donor=tallies([r for r in rows if r['bounds']]),stats=sum((Counter(r['stats'])for r in rows),Counter()),first_three_caps={k:evidence(k)for k in ('formal','pending','text','read','anyarg','full')},activated=tallies(active),no_full=len(rows)-len(active),diverging_from_full=comp,gate_pass=gate,spend={**{k:spend(k)for k in ('full',*branches)},'D_caps':[sum(a)for a in zip(*(r['bounds']for r in active))]},distinct_modified_inputs=sum(len(set(r['pick'].values()))for r in active),unmodified_D_inputs=len(active),labels_opened=False,new_model_calls=0)
print(json.dumps(summary,sort_keys=True,indent=2))
