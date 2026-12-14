"""Offline verification on numeric summaries only. No source, gold identifiers or credentials required."""
import json,math,hashlib
from collections import Counter
from pathlib import Path
def total(arr):
 s=Counter()
 for r in arr:s.update(r)
 return dict(sorted(s.items()))
def paired(w,l):
 n=w+l
 return round(min(1,2*sum(math.comb(n,k) for k in range(min(w,l)+1))/2**n),9)
def check(rows):
 arms=list(rows[0]['arms']);a={k:total(r['arms'][k] for r in rows) for k in arms};stats=total(r['stats'] for r in rows)
 v={}
 for k in arms:
  if k=='pair':continue
  d=[r['arms']['pair'].get('func',0)-r['arms'][k].get('func',0) for r in rows]
  w,l=sum(i>0 for i in d),sum(i<0 for i in d)
  s=total(r['pairs'][k] for r in rows)
  assert sum(d)==s.get('func_plus',0)-s.get('func_minus',0)==a['pair']['func']-a[k]['func']
  assert s.get('line_plus',0)-s.get('line_minus',0)==a['pair']['lines']-a[k]['lines']
  v[k]=dict(s,issue_wins=w,issue_losses=l,sign_p=paired(w,l))
 return dict(stats=stats,arms=a,vs=v)
def compute():
 f=Path('paired-counts.jsonl');records=list(map(json.loads,f.read_text().splitlines()))
 assert len(records)==263 and all(r['split'] in ('audit','discovery') for r in records)
 ans={k:check([r for r in records if k=='all' or r['split']==k]) for k in ('all','discovery','audit')}
 ans['paired_counts_sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
 return ans
if __name__=='__main__':
 a=compute();assert json.loads(Path('summary.json').read_text())==a
 print('Verified: 263 anonymous issue rows, matching arm, coverage, cost and paired-difference summaries.')
