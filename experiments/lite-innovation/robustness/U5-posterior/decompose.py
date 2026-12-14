"""Nested decomposition of a frozen simple posterior; no training on internal-check records."""
import hashlib, json, sys
from pathlib import Path
from fit import sha,write,table,read_data,fit,BASE,L
from post import PIN,project
from score import evaluate
import numpy as np
P={0,3,10,11,12,13,15,17,19,21}
O={1,4,5,6,7,8,9}
A={2};B={14,16,18,20,22};FULL=set(range(23))
assert P|O|A|B==FULL and sum(map(len,[P,O,A,B]))==len(FULL)
def add(i,r,fs):
 simple,votes,first=project(i,r,fs)
 locs={p:[j for j,(f,_) in enumerate(r['keys']) if f==p] for p,_ in r['keys']}
 perm={}
 for p,ix in locs.items():
  v=sorted(ix,key=lambda j:sha((i+':selected:'+str(j)).encode()))
  perm.update(dict(zip(ix,v)))
 tmp={**r,'selected':[perm[j] for j in r['selected']]}
 placebo,_,_=project(i,tmp,fs)
 out=[]
 for a,b in zip(simple,placebo):
  u=a['simple'];v=b['simple'];e=u.copy()
  for k in B:e[k]=u[2]*u[k-1]
  assert all(v[j]==u[j] for j in sorted(FULL-B))
  def take(idx):return [u[j] for j in sorted(idx)]
  out.append(dict(P=take(P),O=take(O),Count=take({1,4,5,6}),Position=take({7,8,9}),PO=take(P|O),POA=take(P|O|A),POB=take(P|O|B),S=u,
                  Peer=v,Expect=e))
 return out,votes,first
def run(root,slates,part):
 assert sha(slates.read_bytes())==PIN and part in ('dev','check')
 rows,shas=read_data(part)
 prior=table(root/'cross.jl');pool=table(root/'pool.jl');learn=table(root/'learn.jl');slate=table(slates)
 ids=[i for i in prior if i in rows]
 D=[i for i in ids if rows[i]['part']=='dev'];T=[i for i in ids if rows[i]['part']==part]
 assert len(D)==177 and set(D)==(set(prior)&set(learn)) and len(T)==(177 if part=='dev' else 86)
 y={i:pool[i]['files'].index(learn[i]['file']) if learn[i]['file'] in pool[i]['files'] else -1 for i in D}
 if part=='dev':
  folds=[('main',[i for i in D if rows[i]['fold']!=f],[i for i in D if rows[i]['fold']==f]) for f in range(5)]
 else:folds=[('main',D,T)]
 for r in sorted({rows[i]['repo'] for i in T}):
  folds.append(('loro',[i for i in D if rows[i]['repo']!=r],[i for i in T if rows[i]['repo']==r]))
 u=Path('U5-'+part+'.json');assert sha(u.read_bytes())==json.loads(u.with_suffix('.lock').read_bytes())['pred']
 old=json.loads(u.read_bytes())['rows'];retain=['Votes','First','L','loo',*BASE]
 out={i:dict(repo=rows[i]['repo'],width=rows[i]['width'],source=rows[i]['source'],txt_changed=rows[i]['txt_changed']) for i in T}
 for i in ids:
  data,votes,first=add(i,slate[i],pool[i]['files'])
  assert len(data)==len(rows[i]['data'])
  for z,a in zip(rows[i]['data'],data):z.update(a)
  if i in out:
   for mode in ('main','loro'):
    out[i][mode]={k:old[i][mode][k] for k in ['original']+retain}
    assert out[i][mode]['Votes']==votes and out[i][mode]['First']==first
 arms={n:L+' loo '+n for n in ('P','O','Count','Position','PO','POA','POB','S','Peer','Expect')}
 for name,fields in arms.items():
  Z={i:np.array([[v for k in fields.split() for v in r[k]] for r in rows[i]['data']],dtype=float) for i in ids}
  for mode,tr,te in folds:
   assert not set(tr)&set(te) and set(tr)<=set(D)
   if mode=='loro':assert not {rows[i]['repo'] for i in tr}&{rows[i]['repo'] for i in te}
   w=fit(Z,tr,y)
   for i in te:
    choice=np.argsort(-Z[i]@w,kind='stable')[:10].tolist()
    assert len(set(choice))==10 and name not in out[i][mode]
    if name=='S':assert choice==old[i][mode]['Simple']
    out[i][mode][name]=choice
  print(part,name,flush=True)
 arms.update({k:'U5-archived' for k in retain})
 o=Path('U5B-'+part+'.json')
 write(o,{'inputs':shas,'rows':out,'slates':PIN,'pins':{m:sha((root/m).read_bytes()) for m in ['pool.jl','cross.jl','learn.jl','fields.jl','source.jl','lineage.json']}})
 write(o.with_suffix('.lock'),{'pred':sha(o.read_bytes()),'arms':arms})
if __name__=='__main__':
 assert not sys.flags.optimize
 cmd,root,slates,part=sys.argv[1:];assert cmd in ['predict','score']
 if cmd=='predict':run(Path(root),Path(slates),part)
 else:evaluate(Path(root),part,tag='U5B',pair={'S':['PO','POA','POB','Peer','Expect','P','O','Count','Position','Votes','First','loo'],
                                              'PO':['P','O','loo'],'P':['loo'],'O':['loo','Count','Position','First','Votes']})
