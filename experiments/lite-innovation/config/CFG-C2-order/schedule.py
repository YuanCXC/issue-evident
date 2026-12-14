"""Fixed-set postprocessing using frozen CFG-C projections only."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[2])))
from replay import *
def ordered(row,k,coef):
 first=row[k]['first'];order=sorted(first);active=row['active']
 arms={'base':first,'ordinary':order,'ordinary_active':order if active else first}
 for m,a in coef.items():
  if not active:arms[m]=first;continue
  v=dict(row['vote'][m])
  arms[m]=sorted(first,key=lambda j:(-row[k]['logits'][j]-a*math.log1p(v.get(j,0)),j))
  assert len(set(first))==len(first)==10
 assert all(set(p)==set(first) and len(p)==len(first) for p in arms.values())
 return arms
def assignments(rows,params):
 return {k:[ordered(r,k,params[r[k]['fold']]['weight']) for r in rows] for k in ('main','loro')}
def locked(path,p):
 rows,params=[json.loads((path/(p+'.'+k+'.json')).read_text()) for k in ('rows','params')]
 assert lock(rows,params)==json.loads((path/(p+'.seal.json')).read_text())
 preds=assignments(rows,params)
 frozen=dict(n=len(rows),active=sum(r['active'] for r in rows),input=rowhash(rows),weights=rowhash(params),prediction=rowhash(preds),diff_direct={k:sum(x['full']!=x['direct'] for x in v) for k,v in preds.items()})
 return frozen,rows,preds
def main():
 mode,path,p=sys.argv[1],Path(sys.argv[2]),sys.argv[3]
 assert mode in ('seal','score','verify')
 seal,rows,preds=locked(path,p)
 save_or_check(p+'.fixed.seal.json',seal,mode!='seal')
 print(seal)
 if mode=='seal':return
 if len(sys.argv)>4:
  R=Path(sys.argv[4])
  labels=label_projection(R,p,[r['iid'] for r in data(R,p)])
  save_or_check(p+'.labels.json',labels,False)
 else:labels=json.loads((path/(p+'.labels.json')).read_text())
 s={k:stats(rows,u,labels) for k,u in preds.items()}
 for k,d in s.items():
  for arm in d['metrics']:
   d['metrics'][arm]['hit3']=sum(y in v[arm][:3] for y,v in zip(labels,preds[k]))
  assert all(v['diff_set']==v['rescue']==v['loss']==0 for v in d['compare'].values())
  print(k,d['metrics'],d['compare']['direct'],d['deletion_delta_rr10']['direct'])
 h=s['loro']['metrics']
 s['screen']=s['main']['screen'] and h['full']['rr10']>h['direct']['rr10'] and seal['diff_direct']['main']>=4
 save_or_check(p+'.fixed.summary.json',s,mode=='verify');print('screen',s['screen'])
if __name__=='__main__':main()
