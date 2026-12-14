"""Score the sealed decisions using only the requested split. No fitted features here."""
import hashlib,json,sys,itertools,math
from pathlib import Path
import numpy as np
def sha(x):return hashlib.sha256(x).hexdigest()
def keyed(i):return sha(('consistency-2026:'+i).encode())[:12]
def table(p):return {keyed(x['iid']):x for x in map(json.loads,open(p))}
def get(path):return json.loads(path.read_bytes())
def rank(order,t):return 1/(1+order.index(t)) if t in order else 0.
def pvalue(d):
 d=d[d!=0]
 switch=abs(d.sum())-1.e-10
 if len(d)<18:
  v=np.array([0.])
  for t in d:v=np.r_[v+t,v-t]
  return float(np.mean(abs(v)>=switch))
 rng=np.random.default_rng(66843)
 return (1+sum(int(np.sum(abs((2*rng.integers(0,2,(256,len(d)))-1)@d)>=switch)) for _ in range(128)))/32769
def evaluate(root,part,tag='U',pair=None):
 assert part in ('dev','check')
 if pair is None:pair={'U1':['L','sham','loo'],'U2':['adj','reverse','shuffle'],'U3':['marginal','placebo']}
 file=Path(tag+'-'+part+'.json')
 lock=get(file.with_suffix('.lock'))
 assert sha(file.read_bytes())==lock['pred']
 obj=get(file)
 for p,h in obj['inputs'].items():assert sha(Path(p).read_bytes())==h
 for p,h in obj['pins'].items():assert sha((root/p).read_bytes())==h
 rows=obj['rows'];idx=sorted(rows)
 assert len(rows)==(177 if part=='dev' else 86)
 pool=table(root/'pool.jl')
 # Only discovery truth in discovery evaluation; no other labels are consulted.
 Y=table(root/('learn.jl' if part=='dev' else 'truth.jl'))
 y={i:pool[i]['files'].index(Y[i]['file']) if Y[i]['file'] in pool[i]['files'] else -1 for i in idx}
 assert all(pool[i]['split']==('discovery' if part=='dev' else 'audit') for i in idx)
 compare={'n':len(rows),'targets_in_pool':sum(t>=0 for t in y.values()),'pred_sha256':lock['pred'],'source_read':sum(z['source'] for z in rows.values()),
          'source_pool':sum(z['width'] for z in rows.values()),'stripped_format_diff':sum(z['txt_changed'] for z in rows.values())}
 for mode in ('main','loro'):
  R={};S={};M={}
  for a in ['original']+sorted(lock['arms']):
   ranks=[]
   for i in idx:
    order=rows[i][mode][a]
    assert len(order)==len(set(order))==10 and all(0<=j<rows[i]['width'] for j in order)
    ranks.append(rank(order,y[i]))
   rr=np.array(ranks);R[a]=rr
   S[a]={'Hit1':int((rr==1.).sum()),'Hit10':int((rr>0.).sum()),'MRR10':round(float(rr.mean()),8)}
  for k,ctrl in pair.items():
   A=R[k];M[k]={}
   for cmp in dict.fromkeys(ctrl+['original','P5minus','P5','fields','fields+P5','L']):
    B=R[cmp];d=A-B;g=(A>0)&(B==0);h=(B>0)&(A==0)
    active=[i for i in idx if rows[i][mode][k]!=rows[i][mode][cmp]]
    flip=[i for i in active if set(rows[i][mode][k])!=set(rows[i][mode][cmp])]
    M[k][cmp]={'delta_mrr':round(float(np.mean(d)),8),'up':int((d>0).sum()),'down':int((d<0).sum()),
      'gain':int(g.sum()),'harm':int(h.sum()),'changed_order':len(active),'changed_set':len(flip),
      'gain_ids':[i for i,v in zip(idx,g) if v],'harm_ids':[i for i,v in zip(idx,h) if v],
      'signflip_p':round(pvalue(d),8)}
   print(part,mode,k,' '.join('%s %.5f %d'%(a,S[a]['MRR10'],S[a]['Hit10']) for a in [k]+ctrl),flush=True)
  print(part,mode,' '.join('%s %.5f %d'%(a,S[a]['MRR10'],S[a]['Hit10']) for a in ['original','P5minus','P5','fields','fields+P5','L']),flush=True)
  compare[mode]={'metrics':S,'comparisons':M}
 p=Path(tag+'-'+part+'-summary.json')
 z=(json.dumps(compare,sort_keys=True,indent=1,allow_nan=False)+'\n').encode()
 if p.exists():assert z==p.read_bytes()
 else:p.write_bytes(z)
 print(p,sha(z))
if __name__=='__main__':
 assert not sys.flags.optimize
 evaluate(Path(sys.argv[1]),sys.argv[2])
