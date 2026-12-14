"""Run in the copied U1 workspace with its fit.py, score.py and this post.py together."""
import hashlib, json, math, sys
from pathlib import Path
from collections import defaultdict, Counter
from fit import sha,write,table,read_data,fit,BASE,L
from score import evaluate
import numpy as np
PIN='110d6ac58f9b6f6fbc37fc67887013dc067bbfe4f2f0c0264c7bb1e5e1a099c5'
def null(groups,idx,sel):
 # Coefficients of a product of group-specific hypergeometric probability generating functions.
 p=[1.]
 for g in groups:
  N=len(g);K=len(g&idx);n=len(g&sel)
  if not K:continue
  q=[math.comb(K,m)*math.comb(N-K,n-m)/math.comb(N,n) for m in range(min(K,n)+1)]
  tmp=[0.]*(len(q)+len(p)-1)
  for a,x in enumerate(p):
   for b,y in enumerate(q):tmp[a+b]+=x*y
  p=tmp
 k=len(sel&idx);assert abs(sum(p)-1.)<1.e-10 and p[k]>0
 mu=sum(j*z for j,z in enumerate(p));v=sum((j-mu)**2*z for j,z in enumerate(p))
 check=sum(len(g&idx)*len(g&sel)/len(g) for g in groups)
 assert abs(mu-check)<1.e-9
 return [mu/5,(k-mu)/3,(k-mu)/math.sqrt(1+v),-math.log(sum(p[k:]))/5,-math.log(sum(p[:k+1]))/5]
def project(i,r,files):
 keys=[p for p,_ in r['keys']];order=r['selected'];S=set(order);B=set(range(len(keys)))
 assert len(S)==len(order)==10 and S<=B and len(B) in (25,26)
 P=set(j for j in r['p'] if isinstance(j,int))
 V=set(j for j in r['a'][:10] if isinstance(j,int))&set(j for j in r['b'][:10] if isinstance(j,int))
 rank=[set(range(5)),set(range(5,10)),B-set(range(10))]
 placebo=set()
 for g in rank:
  placebo.update(sorted(g,key=lambda j:sha((i+':plan:'+str(j)).encode()))[:len(g&P)])
 def divide(bins,named):return [t for a in bins for t in (a&named,a-named) if t]
 groups={'Flat':[B],'Plan':divide([B],P),'Rank':rank,'Fake':divide(rank,placebo),'U5':divide(rank,P)}
 for sets in groups.values():assert set.union(*sets)==B and sum(map(len,sets))==len(B)
 feat=[];votes=[];starts=[]
 for p in files:
  idx={j for j,f in enumerate(keys) if p==f};J=idx&S;n=len(idx);k=len(J);v=min([order.index(a)+1 for a in J]+[99])
  h=1+min(idx) if n else 99
  data=[n/10,k/5,k/max(n,1),int(n>0),int(k>0),int(k>1),int(k>2),
        int(v==1),int(v<=5),1/v if v<99 else 0,int(h==1),int(h<=5),1/h if h<99 else 0,
        len(idx&P)/3,len(J&P)/3,len(idx&V)/5,len(J&V)/5]
  for g in rank:data+= [len(g&idx)/5,len(g&J)/5]
  feat.append({'simple':data,**{m:null(bins,idx,S) for m,bins in groups.items()}})
  votes.append(-k);starts.append(v)
 ballot=sorted(range(len(files)),key=lambda j:(votes[j],starts[j]))[:10]
 first=sorted(range(len(files)),key=lambda j:starts[j])[:10]
 return feat,ballot,first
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
 out={i:dict(repo=rows[i]['repo'],width=rows[i]['width'],source=rows[i]['source'],txt_changed=rows[i]['txt_changed'],
             main=dict(original=list(range(10))),loro=dict(original=list(range(10)))) for i in T}
 for i in ids:
  data,votes,first=project(i,slate[i],pool[i]['files'])
  assert len(data)==len(rows[i]['data'])
  for z,a in zip(rows[i]['data'],data):z.update(a)
  if i in out:
   for mode in ('main','loro'):out[i][mode].update(Votes=votes,First=first)
 U=L+' loo';arms={**BASE,'L':L,'loo':U,'Simple':U+' simple'}
 for name in ('Flat','Plan','Rank','Fake','U5'):arms[name]=arms['Simple']+' '+name
 for name,fields in arms.items():
  X={i:np.array([[v for k in fields.split() for v in r[k]] for r in rows[i]['data']],dtype=float) for i in ids}
  for mode,tr,te in folds:
   assert not set(tr)&set(te) and set(tr)<=set(D)
   if mode=='loro':assert not {rows[i]['repo'] for i in tr}&{rows[i]['repo'] for i in te}
   w=fit(X,tr,y)
   for i in te:
    choice=np.argsort(-X[i]@w,kind='stable')[:10].tolist()
    assert len(set(choice))==10 and name not in out[i][mode]
    if name in BASE:assert choice==prior[i][mode][name]
    out[i][mode][name]=choice
  print(part,name,flush=True)
 arms.update(Votes='simple untrained',First='simple untrained')
 prev=json.loads(Path('U-'+part+'.json').read_bytes())['rows']
 assert all(out[i][mode]['loo']==prev[i][mode]['loo'] for i in T for mode in ('main','loro'))
 o=Path('U5-'+part+'.json')
 write(o,{'inputs':shas,'rows':out,'slates':PIN,'pins':{m:sha((root/m).read_bytes()) for m in ['pool.jl','cross.jl','learn.jl','fields.jl','source.jl','lineage.json']}})
 write(o.with_suffix('.lock'),{'pred':sha(o.read_bytes()),'arms':arms})
if __name__=='__main__':
 assert not sys.flags.optimize
 cmd,root,slates,part=sys.argv[1:];assert cmd in ['predict','score']
 if cmd=='predict':run(Path(root),Path(slates),part)
 else:evaluate(Path(root),part,tag='U5',pair={'U5':['Rank','Plan','Flat','Fake','Simple','Votes','First','loo']})
