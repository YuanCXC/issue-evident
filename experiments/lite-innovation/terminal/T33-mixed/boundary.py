"""Count only physical bounds. No learned switch policy, no deployment score."""
from io33 import *
from collections import Counter
def count(S,G,A):
 c=Counter();possible=[]
 for r in S:
  i=r['id'];g=G[i];t=g['file'];hits=set(g['hit']);D=set(r['p'])
  J=A[i]['eligible'];p=r['new'];wide=r['wide'];n=g['n'];cover=t in D
  assert len(p)==len(J) and D.isdisjoint(wide)and set(p)<=set(wide)
  assert J==[j for j,f in enumerate(r['p'])if f in r['p'][:j]]and bool(J)==bool(p)
  c.update(issues=1,old_targets=n,orig_hits=len(hits),empty=int(not n),existing_file=int(cover),empty_file_present=int(not n and cover),
    prior_opportunity=int(not n and t in p),eligible=int(bool(J)),slots=len(J),pairs=len(p)*len(J),wide_pairs=len(wide)*len(J))
  if not J:continue
  assert A[i]['duplicate']==max(J) and A[i]['low']in J
  assert all(set(r['p'][:j]+r['p'][j+1:])==D for j in J)
  safe=set(J)-hits
  c.update(chosen_differ=int(A[i]['duplicate']!=A[i]['low']),empty_eligible=int(not n),
    risk_slots=len(hits&set(J)),risk_tasks=int(bool(hits&set(J))),forced_loss_if_switch=int(not safe),
    duplicate_at_risk=int(A[i]['duplicate']in hits),low_at_risk=int(A[i]['low']in hits),
    safe_pairs=len(p)*len(safe),empty_new_file_tasks=int(not n and t in p),empty_new_file_pairs=len(J)*int(not n and t in p),
    wide_empty_new_file_tasks=int(not n and t in wide),ordinary_file_only=int(n>0 and t in p))
  if not n and t in wide:
   possible.append(dict(id=i,repo=r['repo'],strict=t in p,slots=len(J),dev=r['dev']))
 return dict(totals=c,opportunity=possible)
def run():
 verify('freeze.sha256');verify('sealed.sha256')
 R=get('pool.b64');G=get('targets.json');A={k:v for f in sorted(Path('seats').glob('*.json'))for k,v in get(f)['seats'].items()}
 assert len(R)==len(A)==len(G)==263
 out={k:count(s,G,A)for k,s in [('all',R),('dev',[r for r in R if r['dev']]),('audit',[r for r in R if not r['dev']])]}
 for k,x in out.items():print(k,dump(x))
 assert out['all']['totals']['old_targets']==276 and out['all']['totals']['orig_hits']==184
 store('boundary.json',out)
if __name__=='__main__':run()
