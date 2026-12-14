"""Paired U4 file MRR and case movements. Queries are the units, never query variants."""
from pathlib import Path
import sys,hashlib,json
import numpy as np
def sha(x):return hashlib.sha256(x).hexdigest()
def keyed(i):return sha(('consistency-2026:'+i).encode())[:12]
def table(p):return {keyed(x['iid']):x for x in map(json.loads,open(p))}
def get(p):return json.loads(p.read_bytes())
def rank(q,y):return 1/(1+q.index(y)) if y in q else 0.
def score(root,part):
 assert part in ('dev','check')
 p=Path('U4-'+part+'.json');h=sha(p.read_bytes());assert h==get(p.with_suffix('.lock'))['pred']
 obj=get(p);u=Path('U-'+part+'.json');assert sha(u.read_bytes())==obj['base']
 for name,h0 in get(u)['pins'].items():assert sha((root/name).read_bytes())==h0
 Y=table(root/('learn.jl' if part=='dev' else 'truth.jl'));pool=table(root/'pool.jl')
 rows=obj['rows'];I=sorted(rows)
 assert len(I)==(177 if part=='dev' else 86)
 assert all(pool[i]['split']==('discovery' if part=='dev' else 'audit') for i in I)
 y={i:pool[i]['files'].index(Y[i]['file']) if Y[i]['file'] in pool[i]['files'] else -1 for i in I}
 ans={'n':len(I),'prediction':h,'projection':obj['base']}
 for mode in ['main','loro']:
  scores={};R={};PA={}
  for name in ['Clean','Blind','Aug','Std','U4']:
   Q=[rows[i][mode][name] for i in I]
   assert all(len(v)==8 and all(len(set(q))==len(q)==10 and all(0<=a<len(pool[i]['files']) for a in q) for q in v) for i,v in zip(I,Q))
   R[name]=np.array([[rank(q,y[i]) for q in v] for i,v in zip(I,Q)])
   a=R[name];r=a[:,1:5];z=a[:,5:]
   scores[name]=dict(MRR=[round(float(x),8) for x in a.mean(0)],H10=(a>0).sum(0).tolist(),
       mean_single=round(float(r.mean()),8),worst_single=round(float(r.min(1).mean()),8),
       avg_single_hits=round(float((r>0).sum()/4),3),joint_single_hits=int((r.min(1)>0).sum()),
       mean_pairs=round(float(z.mean()),8),avg_pairs_hits=round(float((z>0).sum()/3),4))
   print(part,mode,name,'clean',scores[name]['MRR'][0],scores[name]['H10'][0],'single',scores[name]['mean_single'],scores[name]['avg_single_hits'],'worst',scores[name]['worst_single'],'pair',scores[name]['mean_pairs'])
  for name in R:
   if name=='U4':continue
   events={}
   for j,label in enumerate(['A0','A1','A2','A3','A4','B1','B2','B3']):
    a=R['U4'][:,j];b=R[name][:,j]
    events[label]=dict(gain=[i for i,u,v in zip(I,a,b) if u>0 and v==0],
                       harm=[i for i,u,v in zip(I,a,b) if u==0 and v>0],
                       up=int((a>b).sum()),down=int((a<b).sum()),
                       changed_set=sum(set(rows[i][mode]['U4'][j])!=set(rows[i][mode][name][j]) for i in I))
   a=R['U4'][:,1:5];b=R[name][:,1:5]
   d=(a-b).mean(1)
   events['single']=dict(delta=round(float(d.mean()),8),better=int((d>1.e-10).sum()),worse=int((d< -1.e-10).sum()),
                         gain_all=[i for i,u,v in zip(I,a.min(1),b.min(1)) if u>0 and v==0],
                         harm_all=[i for i,u,v in zip(I,a.min(1),b.min(1)) if u==0 and v>0])
   PA[name]=events
  ans[mode]={'metrics':scores,'paired':PA}
 f=Path('U4-'+part+'-summary.json');raw=(json.dumps(ans,sort_keys=True,indent=1)+'\n').encode()
 if f.exists():assert f.read_bytes()==raw
 else:f.write_bytes(raw)
 print(f,sha(raw))
if __name__=='__main__':
 assert not sys.flags.optimize
 score(Path(sys.argv[1]),sys.argv[2])
