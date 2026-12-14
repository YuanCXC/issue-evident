"""Get the sealed T12 model margins. Use only training positives on other repositories and non-audit rows."""
from replay import *
from pathlib import Path
F=json.loads(Path('freeze.json').read_bytes())
for p,h in F.items():assert sha(p)==h
R=rows('input.jsonl');M=matrix(R);P=rows('prediction.jsonl');L=Path('labels.jsonl').read_text().splitlines()
bm=list(range(14));pr=list(range(14,20));sc=list(range(28,34));cl=list(range(34,42))
arms=dict(full=bm+pr+sc+cl,minus=bm+pr+sc,rank_anchor=bm+list(range(14,28)))
out=[]
for j,(r,p)in enumerate(zip(R,P)):
 assert r['iid']==p['iid']
 a={k:v[r['T7'].index(p['victim'])]for k,v in p['picks'].items()if k not in ('D','T7')}
 assert act(r,a)==p
 item={k:r[k]for k in ('iid','repo','audit','transfer','D','T7','pos','n')}
 item.update(arms=a,confidence={},proximity={k:float(M[j][a[k]-len(r['pos']),c])for k,c in [('D_near',28),('rank_near',14),('D_gap',29),('rank_gap',15)]})
 out.append(item)
for g in sorted({r['repo']for r in R}):
 test=[j for j,r in enumerate(R)if r['repo']==g]
 for k,cols in arms.items():
  train=[j for j,r in enumerate(R)if r['repo']!=g and not r['audit']]
  train_matrix=[]
  for j in train:
   l=json.loads(L[j]);assert l['iid']==R[j]['iid'];n=len(R[j]['pos'])
   active=[t-n for t in l['gold']if t>=n]
   if active:train_matrix.append((M[j][:,cols],active))
  w=fit(train_matrix)
  for j in test:
   u=np.round(M[j][:,cols]@w,7)
   assert out[j]['arms'][k]==len(R[j]['pos'])+int(np.argmax(u))
   top=np.sort(u)[-2:];m=round(float(top[1]-top[0]),7);p=round(float(1/np.exp(u-u.max()).sum()),9)
   out[j]['confidence'][k]=[m,p]
seal('../t13/input.jsonl',''.join(dump(t)+'\n'for t in out))
