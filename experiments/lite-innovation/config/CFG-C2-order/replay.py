"""Post-fit replay: reconstruct matched rankings, seal decisions, then score."""
from compare import *
def choose(r,k,coef):
 base=r[k]['first']
 assert len(set(base))==len(base)==10
 out={'base':base,'original':list(range(10))}
 if not r['active']:
  for name in coef:out[name]=base
  return out
 assert len(r[k]['logits'])==r['n']
 def rank(a):return sorted(range(len(a)),key=lambda j:-a[j])[:10]
 assert rank(r[k]['logits'])==base
 assert set(coef)==set(r['vote'])
 for arm,g in coef.items():
  values=dict(r['vote'][arm]);scores=[v+g*math.log1p(values.get(j,0)) for j,v in enumerate(r[k]['logits'])]
  out[arm]=rank(scores)
 return out
def decisions(rows,params):
 return {k:[choose(r,k,params[r[k]['fold']]['weight']) for r in rows] for k in ('main','loro')}
def lock(rows,params):
 z=decisions(rows,params);d={}
 for k,p in z.items():
  d[k]=sum(t['full']!=t['direct'] for t in p)
  assert all(not r['active'] and all(t[h]==t['base'] for h in t if h!='original') or r['active'] for r,t in zip(rows,p))
 return dict(n=len(rows),scored_witness_files=sum(r['files'] for r in rows),events=sum(r['events'] for r in rows),has_fixture=sum(bool(r['events']) for r in rows),has_matches=sum(bool(r['matched']) for r in rows),inspected=sum(r['matched'] for r in rows),active=sum(r['active'] for r in rows),diff=d,decision=rowhash(z),inputs=rowhash(rows),params=rowhash(params))
def verify(p):
 rows,params=[json.loads(Path(p+'.'+k+'.json').read_text()) for k in ('rows','params')]
 seal=lock(rows,params);save_or_check(p+'.seal.json',seal,True)
 return rows,params,seal
def score(p,R=None):
 rows,params,seal=verify(p)
 lab=p+'.labels.json'
 if R:
  labels=label_projection(R,p,[c['iid'] for c in data(R,p)]);save_or_check(lab,labels,False)
 else:labels=json.loads(Path(lab).read_text())
 summary={k:stats(rows,ps,labels) for k,ps in decisions(rows,params).items()}
 h=summary['loro']['metrics']
 summary['screen']=summary['main']['screen'] and h['full']['rr10']>h['direct']['rr10'] and seal['active']>=8 and seal['diff']['main']>=4
 save_or_check(p+'.summary.json',summary,not R)
 print('seal',seal)
 for k in ('main','loro'):print(k,summary[k]['metrics'],summary[k]['compare']['direct'])
 print('screen',summary['screen'])
if __name__=='__main__':score(sys.argv[1],Path(sys.argv[2]) if len(sys.argv)>2 else None)
