"""Diagnostic only. Input positions are anonymous 045 indices, common across the five frozen records."""
from pathlib import Path
import sys,json,hashlib,math
def read(path):return json.loads(path.read_text())
def hashval(z):
 raw=json.dumps(z,sort_keys=True,separators=(',',':'),ensure_ascii=False)+'\n';return hashlib.sha256(raw.encode()).hexdigest()
def cfg(rows):
 methods=('full','no_decl','declaration','name','no_alias','bm25','first')
 result=[]
 for x in rows:
  old=x['rank'];d={'base':old,'original':list(range(10))}
  for m,j in zip(methods,[*x['arms'],x['bm'],0]):
   d[m]=([j]+[p for p in old if j!=p])[:10] if x['active'] else old
  result.append(d)
 return result
def calibrated(rows,params,fixed):
 def one(r,k):
  z=r[k];base=z['first'];weights=params[z['fold']]['weight']
  x={'base':base}
  if fixed:x.update(ordinary=sorted(base),ordinary_active=sorted(base) if r['active'] else base)
  else:x.update(original=list(range(10)))
  for m,c in weights.items():
   x[m]=base
   if not r['active']:continue
   f=dict(r['vote'][m]);values=[v+c*math.log1p(f.get(j,0)) for j,v in enumerate(z['logits'])]
   order=sorted(range(len(values)),key=lambda j:-values[j])
   x[m]=[j for j in order if not fixed or j in base][:10]
   assert not fixed or set(x[m])==set(base)
  return x
 return {k:[one(r,k) for r in rows] for k in ('main','loro')}
def unique(P,Y,K):
 H={key:{m:{j for j,y in enumerate(Y) if y in doc[j][m][:K]} for m in doc[0]} for key,doc in P.items()}
 b=H[next(iter(H))]['base'];assert all(h['base']==b for h in H.values())
 def aggregate(keys):
  full=set.union(*(H[k]['full'] for k in keys))
  ctrl=set.union(*(s for k in keys for m,s in H[k].items() if m not in ('full','original','ordinary','ordinary_active')))
  return dict(add_full=len(full-b),lost_all=len(b-full),control_gain_union=len(ctrl-b),only_full=len(full-ctrl),only_control=len(ctrl-(full|b)))
 a={k:aggregate([k]) for k in P}
 extra={k:h['full']-b for k,h in H.items()}
 return dict(n=len(Y),base=len(b),joint=aggregate(list(P)),individual=a,BC_overlap=len(extra['B']&extra['C']) if len(P)>1 else None)
def combine(A,B,C,D,S):
 I=read(A/'discovery.identity.json');rows=read(A/'cfg.discovery.input.json');Y=read(A/'cfg.discovery.labels.json')
 P={'A':cfg(rows)}
 f=read(A/'cfg.discovery.seal.json')
 assert hashval(P['A'])==f['decisions'] and hashval(rows)==f['features']
 for key,p in zip(('B','C','D'),(B,C,D)):
  assert I==read(p/'discovery.identity.json') and Y==read(p/'discovery.labels.json')
  v=read(p/'discovery.rows.json');w=read(p/'discovery.params.json');seal=read(p/'discovery.seal.json')
  assert all(r['n']==t['n'] and r['repo']==t['repo'] and t['main']['first']==r['rank'] for r,t in zip(rows,v))
  z=calibrated(v,w,False)
  assert hashval(z)==seal['decision'] and hashval(v)==seal['inputs'] and hashval(w)==seal['params']
  P[key]=z['main']
 result={'development':{str(k):unique(P,Y,k) for k in (1,3,10)}}
 for phase in ('discovery','audit'):
  rows=read(S/(phase+'.rows.json'));params=read(S/(phase+'.params.json'));y=read(S/(phase+'.labels.json'))
  if phase=='discovery':assert y==Y and rows==read(C/'discovery.rows.json') and params==read(C/'discovery.params.json')
  z=calibrated(rows,params,True);seal=read(S/(phase+'.fixed.seal.json'))
  assert hashval(z)==seal['prediction'] and hashval(rows)==seal['input'] and hashval(params)==seal['weights']
  result[phase+'_fixed']={k:{str(t):unique({'C2':z[k]},y,t) for t in (1,3,10)} for k in z}
 return result
if __name__=='__main__':
 d=combine(*map(Path,sys.argv[1:]));print(json.dumps(d,sort_keys=True,indent=2))
