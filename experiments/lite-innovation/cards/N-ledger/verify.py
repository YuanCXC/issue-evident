from pathlib import Path
from collections import defaultdict,Counter
import hashlib,json
def plan(rows,sets):
 s=Counter()
 for r in rows:
  groups=set();raw=0;separate=0
  for trial in sets:
   q={r['groups'][a] for a in trial}
   if len(q)<2:continue
   raw+=len(trial);separate+=len(q);groups.update(q)
  if not groups:continue
  s['issues']+=1;s['nonshared_arms']+=raw;s['separate_experiments']+=separate;s['unique']+=len(groups)
  s['input_tokens']+=sum(r['tokens'][g] for g in groups)
  s['historical_hash_matches']+=sum(g in r['seen'] for g in groups)
  s['two_repeats']+=2*len(groups)
 return dict(s)
def compute():
 f=Path('groups.jsonl');rs=list(map(json.loads,f.read_text().splitlines()))
 assert len(rs)==263
 a=rs[0]['groups'];out={}
 for m in ['paired','plus_lex','strong','direct_plus_214','all_rules']:
  sets=[];details={}
  for n in 'JKLM':
   trial=[n+'/full',n+'/minus']
   if m in ['plus_lex','strong']:trial.append(n+'/lex')
   if m=='strong':trial+=[n+'/'+v for v in ['same_card_lex','rank','greedy','no_link'] if n+'/'+v in a]
   if m=='direct_plus_214':trial+=['214-D','H']
   if m=='all_rules':trial=[q for q in a if q.startswith(n+'/')]+['214-D','H']
   sets.append(trial);details[n]=plan(rs,[trial])
  details['joint']=plan(rs,sets)
  out[m]=details
 out['H_vs_214']=plan(rs,[['214-D','H']])
 out['H_vs_J_local_lex']=plan(rs,[['H','J/same_card_lex']])
 out['J_routing_vs_equal_lex']=plan(rs,[['J/same_card_lex','J/lex']])
 out['K_routing_vs_equal_lex']=plan(rs,[['K/same_card_lex','K/lex']])
 out['groups_digest']=hashlib.sha256(f.read_bytes()).hexdigest()
 return out
if __name__=='__main__':
 q=compute();assert q==json.loads(Path('summary.json').read_text());print('PASS: 263 anonymous prompt partitions, matching per-experiment and union counts.')
