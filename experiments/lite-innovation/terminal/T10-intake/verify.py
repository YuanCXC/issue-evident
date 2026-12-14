"""Recompute scores from the locked S examples and reject malformed local submissions."""
from reachability import *
from paired import compare
import tempfile
def evaluate():
 s=HERE/'start.jsonl';u=HERE/'interval.jsonl'
 out={'reach':run(s,u,True),'between':compare(s,u,True),'start_D':compare(s,None,True),'interval_D':compare(u,None,True)}
 a=out['reach']['groups'];q=out['between']
 require([a['all'][k] for k in ('n','targets','base_coverage','new_coverage','added','lost','pair_set_diff','pair_target_set_diff')]==[263,276,195,199,4,0,61,0],'bad coverage')
 require([a['original_audit'][k] for k in ('n','targets','base_coverage','new_coverage','old_T7','added','lost','pair_set_diff')]==[86,90,60,62,60,2,0,18],'bad audit')
 require(q['all']['needed_for_hit_gap']==79 and q['original_audit']['needed_for_hit_gap']==25,'bad paired endpoints')
 return out
def negative():
 b=get(HERE/'reference.jsonl');x=next(iter(get(HERE/'start.jsonl').values()));r=b[x['iid']]
 with tempfile.TemporaryDirectory()as d:
  f=Path(d)/'candidate.jsonl'
  for z in [dict(x,snapshot_id='wrong'),dict(x,changes=[[1,r['base'][0]]]),dict(x,prompt_sha256=r['base_hash']),dict(x,prompt_tokens=r['base_tokens']+1),dict(x,targets=[]),dict(x,changes=[[-1,x['changes'][0][1]]])]:
   f.write_text(dump(z)+'\n',encoding='utf8')
   try:ingest(b,f,True)
   except ValueError:continue
   raise RuntimeError('invalid input was accepted')
  f.write_text(dump(x)+'\n',encoding='utf8')
  try:ingest(b,f,False)
  except ValueError:return
  raise RuntimeError('sparse input requires explicit --sparse')
if __name__=='__main__':
 for row in (HERE/'SHA256SUMS').read_text().splitlines():
  s,n=row.split(maxsplit=1);require(h((HERE/n).read_bytes())==s,'content mismatch: '+n)
 for f,d in json.loads((HERE/'candidate_freeze.json').read_bytes()).items():require(h((HERE/f).read_bytes())==d,'input mismatch')
 negative()
 require(evaluate()==json.loads((HERE/'summary.json').read_bytes()),'replay differs')
 print('PASS 263/86 coverage, 61/18 changed pairs, 79/25 unresolved outputs; 7 malformed inputs rejected.')
