"""Post hoc attribution of a control, not a second pilot or a new arm."""
from pathlib import Path
from collections import Counter
import sys,json
sys.path.insert(0,str(Path(__file__).resolve().parent))
from score import read
from b1 import ARMS
def material(r,p):
 u=r['base'].copy()
 for idx,cost_key,*_ in p[1]:u[idx]=cost_key
 assert len(set(u))==len(u)
 return set(u)
def get():
 pred,gold=(read(k,None)for k in ('pred','gold'))
 stats=Counter();examples=Counter()
 alt={a:Counter()for a in ARMS};legacy={}
 for r,(_,t)in zip(pred,gold,strict=True):
  y=set(t);offers=r['offers'];hist=r['hist'];q=hist['Qfree']
  base=material(r,q);full=material(r,offers.get('B1',q))
  vis=material(r,offers.get('visible_only',q));acted='visible_only'in offers
  assert not acted or 'B1'in offers
  stats.update(n=1,visible_offered=int(acted),visible_vs_Qfree_changes=int(vis!=base),
               visible_vs_Qfree_plus=len((vis-base)&y),visible_vs_Qfree_minus=len((base-vis)&y),
               visible_group_B1_loss=len((vis-full)&y) if acted else 0,
               fallback_group_B1_loss=len((vis-full)&y) if not acted else 0,
               any_B1_unique_vs_visible=len((full-vis)&y))
  for a,v in hist.items():
   other=material(r,v);examples[a]+=len((vis-base)&other&y)
   legacy.setdefault(a,Counter()).update(visible_gains=len((vis-other)&y),visible_losses=len((other-vis)&y),different=int(vis!=other))
  for a in ARMS:
   t=material(r,offers.get(a,q))if acted else base
   alt[a].update(hit=len(t&y),changed_vs_visible=int(t!=vis),
                 visible_gains=len((vis-t)&y),visible_losses=len((t-vis)&y))
 return dict(observations=stats,visible_vs_legacy=legacy,visible_increment_already_covered_by=examples,only_19_visible_eligible_else_Qfree=alt)
if __name__=='__main__':print(json.dumps(get(),sort_keys=True,indent=1))
