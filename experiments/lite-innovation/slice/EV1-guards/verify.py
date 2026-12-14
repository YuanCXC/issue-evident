"""Validate the redacted structural census; no target inputs or untrusted code."""
from collections import Counter
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import ev1 as e
def tests():
 # Self-authored static fixtures. Only the parser runs.
 text=b'if check:\n    class A:\n        def a(self): pass\nelse:\n    def b(): pass\ndef c():\n    if flag:\n        def d(): pass\n'
 _,db,guards,p=e.structure(text)
 routes={k:p[v[0][1]]for k,v in db.items()}
 assert len(guards)==1 and routes['a']==((0,0),)and routes['b']==((0,1),)and not routes['c']and not routes['d']
 assert not e.distinct({5},{5})and not e.distinct(set(),{2})and e.distinct({5},{5,7})
def run():
 assert __debug__
 for f in ('method.sha256','observations.sha256'):
  for line in Path(f).read_text().splitlines():
   dig,path=line.split();e.b.check(Path(path),dig)
 tests()
 rows=list(map(json.loads,Path('observations.jl').read_bytes().splitlines()))
 assert len(rows)==177
 extra=Counter();detail=[]
 for r in rows:
  c=r['ct'];assert set(r)=={'g','ct','events'}
  if c.get('blocked'):
   assert not r['events'];continue
  assert c['safe']==c['archives']==1
  assert c.get('filtered',0)+c['scanned']+c['missing']<=c['keys']
  assert c['resolved']+c.get('unbound',0)==c['scanned']
  assert c['marker_fit']<=c['env_marker']<=c['guarded']<=c['resolved']
  assert c['marker_fit']<=c['guarded_fit']<=c['guarded']
  extra.update(core_and_dual=c['any_core']*c['dual'],text_and_dual=c['any_explicit']*c['dual'],
               coarse_and_dual=c['widening_metadata']*c['dual'],paired_priority_incomplete=int(c['keys']>c.get('filtered',0)+c['resolved']))
  for g in r['events']:
   ver,os,cpu,a,b,shared,x,y,u,v,pair,fit=g
   assert pair==int(bool(a and b and a+b-shared>=2))
   assert not fit or pair and c['dual']
   assert not(u or v)or c['dual']
   if pair:
    detail.append(dict(nickname_left=a,nickname_right=b,overlapping_keys=shared,bound_left=x,bound_right=y,
                     fitting_left=u,fitting_right=v,widened_pair_fits=fit,environment_marker=int(bool(ver or os or cpu)),
                     possible_environment=c['any_explicit'],possible_metadata=c['widening_metadata']))
  if any(g[3]and g[4]and not g[10]for g in r['events']):extra['same_key_both_branches']+=1
  # Diagnostic only. The prelocked threshold remains the more permissive test.
  extra['both_have_exclusive_key']+=int(any(min(g[3],g[4])>g[5] for g in r['events']))
 out=e.census(rows)
 out.update(extra=extra,opposing_arms=detail)
 for name in ('cases','groups','projects'):
  for k in ('any','loose_pair','loose_fit','bound_pair','paired_fit','one_bound','one_fit'):
   for suffix in ('','_marker','_explicit','_coarse_meta','_marker_explicit','_marker_meta'):
    out[name].setdefault(k+suffix,0)
 return out
if __name__=='__main__':print(json.dumps(run(),sort_keys=True,indent=1))
