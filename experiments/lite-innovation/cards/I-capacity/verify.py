"""Check anonymized per-issue capacity diagnostics. Never generates new predictions."""
from collections import Counter
from pathlib import Path
import json,hashlib
def score(data):
 ans={}
 for arm in ('G','H'):
  n=Counter()
  for r in data:
   v=Counter(r[arm]);n.update(v)
   assert v['visible']+v['hidden']==v['eligible']
   for pre in ('','known_'):
    assert v[pre+'hidden']>=v[pre+'old_rows_in_function']>=v[pre+'nonblank_old']>=v[pre+'fits_any']>=v[pre+'fits_preserve_signature']>=v[pre+'fits_behavior_line']>=v[pre+'fits_behavior_outside_194']>=v[pre+'fits_H_chosen_slot']
    assert v[pre+'H_swap_active']>=v[pre+'fits_H_chosen_slot']
  ans[arm]=dict(sorted(n.items()))
 return ans
def compute():
 p=Path('capacity-counts.jsonl');rs=list(map(json.loads,p.read_text().splitlines()))
 assert len(rs)==263
 ans={k:score([r for r in rs if k=='all' or r['split']==k]) for k in ('all','discovery','audit')}
 for a,expected in [('G',110),('H',111)]:
  d=ans['all'][a];assert d['eligible']==161 and d['visible']==expected and d['known_hidden']==3
 ans['anonymous_counts_sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
 return ans
if __name__=='__main__':
 assert compute()==json.loads(Path('summary.json').read_text())
 print('PASS: post-hoc capacity counts; not an online policy, model output or score gain.')
