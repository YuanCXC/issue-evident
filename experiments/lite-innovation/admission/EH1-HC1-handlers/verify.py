"""Verify and aggregate the redacted records, using Python stdlib only."""
from pathlib import Path
from collections import Counter
import hashlib,json,sys
here=Path(__file__).resolve().parent
data=(here/(sys.argv[1] if len(sys.argv)>1 else 'rows.jl')).read_bytes()
rows=[json.loads(ln) for ln in data.splitlines()]
assert __debug__ and len(rows)==177 and [r['k']for r in rows]==list(range(177))
assert sum(x['guard']=='rd1'for x in rows)==6
good=[r for r in rows if not r['guard']]
for r in rows:
 if r['guard']:
  assert set(r)=={'k','g','guard'}
  continue
 assert 0<=r['slots']<=2 and ('caps'in r)==(r['slots']==2)
 assert r['stats']['cards']<=r['original_cards']
 assert r['stats']['verified']>=r['stats']['cards']
 assert not r['strict']
 assert r['stats']['archives']==1
 assert sum(x['incumbent'] for x in r['eh'])<=1 and sum(x['first'] for x in r['eh'])<=1
 for x in r['eh']:
  assert not set(x['features'])-{'name','raise','simple','scope','known'}
  assert 'known' not in x['features']or 'scope'in x['features']
  assert x['incumbent']+x['orig']+x['first']<=1
  if x['meter']:
   assert not x['orig']and not x['first']and r['slots']==2
   assert len(x['meter'])==4 and all(0<a<=b for a,b in zip(x['meter'],r['caps']))
 for card in r['hc']:
  assert card['c'].get('fit',0)==len(card['fits'])
  for v in card['fits']:
   assert len(v['actual'])==4 and all(0<a<=b for a,b in zip(v['actual'],v['caps']))
   assert v['actual'][0]==v['caps'][0] and 1<=v['added']==v['dropped']<=3
def summarize(p):
 pairs=[(r,p(r))for r in good if p(r)]
 return {'issues':len(pairs),'repositories':len({r['g']for r,z in pairs}),'units':sum(z for r,z in pairs),'with_second_slot':sum(r['slots']==2 for r,z in pairs)}
tests={'typed':lambda r:r['types'],'wide_nonchain':lambda r:bool(set(r['wide'])-{'chain'}),'chain':lambda r:'chain' in r['wide'],'wide_union':lambda r:bool(r['wide']),'near':lambda r:bool(r['near']),'near_noncode':lambda r:bool(set(r['near'])-{'code'}),'directional':lambda r:len(r['strict'])}
report={'sha256':hashlib.sha256(data).hexdigest(),'manifest':len(rows),'guard':Counter(r['guard']or'allowed'for r in rows),'d_and_q_prompts_rebuilt':len(good),'second_slot':sum(r['slots']==2 for r in good),'all_static':sum((Counter(r['stats'])for r in good),Counter()),'screening':{k:summarize(p)for k,p in tests.items()}}
report['terms']={q:Counter(v for r in good for v in r[q])for q in ('wide','near','strict')}
report['eh_unconditional']={}
for k in ('name','raise','simple','scope','known'):
 result={}
 for stage,pred in (('any',lambda r,x:True),('in_original_d',lambda r,x:x['orig']),('fit',lambda r,x:x['meter']),('incumbent_fit',lambda r,x:x['meter']and x['incumbent']),('alt_fit',lambda r,x:x['meter'] and not x['incumbent']),('alt_wide',lambda r,x:x['meter']and not x['incumbent']and r['wide']),('alt_near',lambda r,x:x['meter']and not x['incumbent']and r['near']),('alternative_strict',lambda r,x:x['meter']and not x['incumbent']and r['strict'])):
  result[stage]=summarize(lambda r:sum(1 for x in r['eh']if k in x['features']and pred(r,x)))
 report['eh_unconditional'][k]=result
hckeys=('protected_op','shown','branch_unseen','anchored','unique_handler','named_subset','resolved','distinct','donorable','fit')
report['hc']={k:{**summarize(lambda r:sum(card['c'].get(k,0)for card in r['hc'])),'cards':sum(1 for r in good for card in r['hc']if card['c'].get(k,0)>0)}for k in hckeys}
for k,v in report['hc'].items():
 assert v['units']>=v['cards']>=v['issues']>=v['repositories']
chain=[report['hc'][k]['issues']for k in hckeys if k!='named_subset']
assert sorted(chain,reverse=True)==chain
assert report['screening']['directional']['issues']==0
report['eh_contrasts']='not run: no directional observation'
v=report['hc']['fit']
report['hc_contrasts']='not run: insufficient feasible packets' if v['issues']<6 or v['repositories']<2 else 'not yet run: must separately freeze selectors'
report['label_reads']=report['model_requests']=0
print(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True))
