"""Partial-identification bound, not a model run, conditional on reusing 208 and 214-D exactly."""
from audit_core import *
from control_text import freeze
def bounds():
 p=root/'raw/208_input.json'
 if not p.exists():p=root/'208_input.json'
 assert hashlib.sha256(p.read_bytes()).hexdigest()=='e045210e181b15bbd42e01580341b1ec529b90ad52b2ac88b302d3b9b11c2392'
 old=json.loads(p.read_text())['inputs']
 assert set(old)==set(I)
 outputs=freeze()
 by=collections.Counter();unresolved=[]; known=0; changed_max=0; changed_actual=0; upper_est=0;bt=0;dt=0
 for r in outputs:
  i=r['iid'];A=data['exchange'][i]['arms']
  v=A['B'] if r['text_move'] else old[i]
  assert v['estimate']<=old[i]['estimate'] and A['D']['estimate']<=old[i]['estimate']
  assert old[i]['width']==len(r['text_abstain'])
  assert (v['sha256']==A['D']['sha256'])==(not r['table_difference'])
  bt+=v['estimate'];dt+=A['D']['estimate']
  if v['sha256']==A['D']['sha256']:
   t=anyhits(T,i);by['same_as_D']+=1;known+=len(t)
  elif v['sha256']==old[i]['sha256']:
   t=set(keys(data['terminal'][i]['reference']));by['same_as_208_only']+=1;known+=len(t)
   assert t==anyhits(T,i)
  else:
   unresolved.append(i); upper_est+=v['estimate']
   by['neither']+=1
   by['neither_candidate_has_target']+=bool(anyhits(C,i))
   changed_max+=len(anyhits(C,i));changed_actual+=len(anyhits(T,i))
   assert set(keys(data['candidates'][i]['covered']['B']))==anyhits(C,i)
   continue
  assert t<=G[i]
 s={'assumption':'Exact prompt reuse restricted to original 208 and 214-D archives only; bounds are NOT predictions or model outputs.',
    'prompt_matches':dict(by),'same_top10_hits_on_matched':known,
    'unmatched_214_D_hits':changed_actual,'unmatched_text_abstain_max_targets':changed_max,
    'unmatched_text_abstain_input_estimate':upper_est,'all_estimate_text_abstain':bt,'all_estimate_D':dt,
    'text_abstain_possible_total_hits':[known,known+changed_max],'actual_D_total_hits':score(T)['hits'],
    'unmatched_prompt_iids':unresolved}
 print(json.dumps(s,indent=2))
 dump('control_bound.json',s)
if __name__=='__main__':bounds()
