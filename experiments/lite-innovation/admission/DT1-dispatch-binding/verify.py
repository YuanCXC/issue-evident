"""Recompute DT1 opportunity bounds from neutral integer rows. No input labels or model results."""
from pathlib import Path
from collections import Counter
import hashlib,json
HERE=Path(__file__).resolve().parent
raw=(HERE/'rows.jl').read_bytes()
rows=[json.loads(x)for x in raw.splitlines()]
assert __debug__ and [r['k']for r in rows]==list(range(177))and sum(r['guard']=='rd1'for r in rows)==6
allowed=[r for r in rows if not r['guard']]
stages=['loose_binding','binding','read_any_table','read_same_hidden_or_shown','read_same_visible','read_both_shown','call_any_table','call_same_hidden_or_shown','call_same_visible','call_both_shown']
metrics=['filtered','cards','files','archives','bytes','missing','unbound','parse_skip']
for mode in ('read','call'):
 metrics.extend(mode+'_'+t for t in ('all','name','visible','visible_name','visible_unresolved','visible_key','report','visible_report','ordinary_report','visible_table'))
for r in rows:
 if r['guard']:assert set(r)=={'k','g','guard'};continue
 c=Counter(r['counts']);cap=r['caps']
 assert c['archives']==1 and r['width']in (25,26)
 assert sum(c[k]for k in ('cards','filtered','missing','unbound','parse_skip'))==r['width']-(cap is not None)
 for mode in ('read','call'):
  vals=[c[mode+'_'+t]for t in ('all','visible','visible_name','visible_key','visible_report','ordinary_report','visible_table')]
  assert vals==sorted(vals,reverse=True)
  assert c[mode+'_visible_name']==c[mode+'_visible_key']+c[mode+'_visible_unresolved']
  assert c[mode+'_name']>=c[mode+'_report']>=c[mode+'_visible_report']
 if r['nkeys']==0:assert not r['choices']and not c['read_report'] and not c['call_report']
 for choice in r['choices']:
  f=set(choice['flags']);cost=choice['cost']
  assert 'loose_binding'in f and not f-set(stages)
  if cost is None:
   assert f=={'loose_binding'}
   continue
  assert 'binding'in f
  for mode in ('read','call'):
   if mode+'_both_shown'in f:assert mode+'_same_visible'in f
   if mode+'_same_visible'in f:
    assert mode+'_same_hidden_or_shown'in f and mode+'_any_table'in f and c[mode+'_visible_table']>=1
   if mode=='call' and 'call_same_visible'in f:assert 'read_same_visible'in f
  if cost['outside']:assert cost['bound']
  if cost['raw']:assert cap and cost['outside']and len(cost['raw'])==3
  if cost['fit']:assert cap and cost['raw']==cost['fit'][:3] and len(cost['fit'])==4 and all(0<a<=b for a,b in zip(cost['fit'],cap))
def tally(p):
 vals=[(r,p(r)) for r in allowed if p(r)]
 return {'issues':len(vals),'groups':len({r['g']for r,w in vals}),'units':sum(w for r,w in vals),'donor':sum(r['caps']is not None for r,w in vals)}
def step(stage,cost,r):
 if stage=='any':return True
 if cost is None:return False
 if stage=='local_fit':return cost['raw']and all(a<=c for a,c in zip(cost['raw'],r['caps']))
 return cost[stage]
levels={key:tally(lambda r:r['counts'].get(key,0)) for key in metrics}
offers={k:{s:tally(lambda r:sum(1 for c in r['choices']if k in c['flags'] and step(s,c['cost'],r)))for s in ('any','bound','outside','local_fit','fit')}for k in stages}
m=offers['call_same_visible']['fit']
report={'selection_stage_permitted':m['issues']>=8 and m['groups']>=2,'decision_comparisons_run':False,'scoring_run':False,'model_requests':0,'sha256':hashlib.sha256(raw).hexdigest(),'scope':Counter(r['guard']or'allowed'for r in rows),'rebuilt_D':len(allowed),'donor':tally(lambda r:r['caps']is not None),'explicit_keys':tally(lambda r:r['nkeys']),'counts':levels,'linkage':offers}
print(json.dumps(report,indent=1,sort_keys=True))
