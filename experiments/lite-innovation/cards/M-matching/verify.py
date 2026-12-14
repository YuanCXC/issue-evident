"""Recompute aggregate tests and unique-prompt counts from anonymous per-issue records only."""
from pathlib import Path
from collections import Counter
import hashlib,json,math
def sig(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def probability(w,l):return round(min(1,2*sum(math.comb(w+l,j) for j in range(min(w,l)+1))/2**(w+l)),9)
def totals(X):
 v=Counter()
 for x in X:v.update(x)
 return dict(sorted(v.items()))
def requested(rows,names):
 # Same prompt within the same issue => 1 charge for an entire complete block, not multiple independent observations.
 n=b=t=0
 for r in rows:
  m=r['m'];hashes={m[a]['id']:m[a]['toks'] for a in names}
  if len(hashes)==1:continue
  n+=1;b+=len(hashes);t+=sum(hashes.values())
 return dict(issues=n,unique_prompts=b,one_block_tokens=t,two_block_requests=2*b)
def cohort(rows):
 arms=list(rows[0]['m']);metrics=totals(r['q'] for r in rows)
 totals_by={a:totals({k:v for k,v in r['m'][a].items() if k!='id'} for r in rows) for a in arms}
 comparisons={}
 for a in arms:
  if a=='full':continue
  delta=[r['m']['full']['f']-r['m'][a]['f'] for r in rows];win=sum(u>0 for u in delta);loss=sum(u<0 for u in delta)
  c=totals(r['diff'][a] for r in rows)
  assert c['win']-c['loss']==sum(delta)
  comparisons[a]=dict(c,issue_wins=win,issue_losses=loss,paired_sign_p=probability(win,loss),**requested(rows,['full',a]))
 req={k:requested(rows,v) for k,v in [('paired',['full','minus']),('core',['full','minus','lex']),('core_plus_H',['full','minus','lex','H']),('every',arms)]}
 return dict(denominators=metrics,arms=totals_by,versus=comparisons,request_bounds=req)
def compute():
 fp=Path('counts.jsonl');rs=[json.loads(x) for x in fp.read_text().splitlines()]
 assert len(rs)==263
 for r in rs:
  caps=r['caps'];ar=r['m']
  assert set(r['diff'])==set(ar)-{'full'} and len(set(v['n'] for a,v in ar.items() if a!='H'))==1
  for a,s in ar.items():
   assert all(t<=c for t,c in zip([s['lines'],s['src'],s['ser'],s['toks']],caps))
   assert s['lines']==ar['H']['lines']
   if a!='H':
    assert s['n']==r['q']['credits']
    assert all(s[k]<=ar['minus'][k]<=ar['H'][k] for k in ['lines','src','ser','toks'])
 d={g:cohort([r for r in rs if g=='all' or r['split']==g]) for g in ['all','discovery','audit']}
 assert d['all']['denominators']['eligible']==161 and d['all']['arms']['H']['f']==111
 d['anonymous_sha256']=sig(fp)
 return d
if __name__=='__main__':
 d=compute();assert d==json.loads(Path('summary.json').read_text())
 print('PASS: 263 rows, equal new-line counts, four budget caps, exact paired totals and prompt groups.')
