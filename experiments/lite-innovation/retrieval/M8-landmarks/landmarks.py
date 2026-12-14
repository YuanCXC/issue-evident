"""Use only path rankings from an archived function-first retrieval and channel contrasts."""
from pathlib import Path
import hashlib,sys,json,math
from collections import Counter
def load(p):return {r['iid']:r for r in map(json.loads,Path(p).read_text().splitlines())}
def sha(b):return hashlib.sha256(b).hexdigest()
def alias(i):return sha(('Lite-M:'+i).encode())[:12]
def write(n,r):Path(n).write_text(json.dumps(r,sort_keys=True,indent=2)+'\n')
def replay(R):
 p,a,x=(load(R/u) for u in ('pool.jl','imports.jl','cross.jl'));assert len(x)==263
 for i in sorted(x):
  assert not p[i]['skip'];old=p[i]['files'][:10]+a[i]['extra'];assert len(set(old))==len(old)==15
  yield i,p[i]['split'],p[i]['files'],old
def pick(F,A,O,P):
 assert len(set(F))==len(F)==10 and len(A)==10
 pool=[f for f in F if f not in O]
 idx={p:j for j,p in enumerate(O[:14])}
 prior=[];semi=[]
 for j,v in enumerate(F):
  if v not in pool:continue
  links=[(h-l,idx[F[h]]-idx[F[l]]) for l in range(j) for h in range(j+1,len(F)) if F[l] in idx and F[h] in idx]
  for buffer,edges in [(prior,[(a,b) for a,b in links if b>0]),(semi,links)]:
   if edges:buffer.append((min(a+abs(b) for a,b in edges),-len(edges),j,v))
 if not prior:return dict(n=0,pool=pool,arms={n:[] for n in ('full','minus','first','rank','votes','rrf')})
 def rs(p):return sum(1./(1+s.index(p)) for s in [F,P,*A] if p in s)
 def fst(key):return [min(pool,key=key)]
 return dict(n=1,pool=pool,arms=dict(full=[min(prior)[-1]],minus=[min(semi)[-1]],first=pool[:1],rank=fst(lambda f:P.index(f) if f in P else 999),votes=fst(lambda f:-sum(f in s for s in A)),rrf=fst(lambda f:-rs(f))))
def seal(R,L):
 for ln in Path('lock.sha256').read_text().splitlines():
  h,n=ln.split();assert sha(Path(n).read_bytes())==h
 raw=L.read_bytes()
 assert hashlib.sha1(b'blob %d\0'%len(raw)+raw).hexdigest()=='d1e842eac2d6bed6b72b7054257b9ed730786534'
 ids={i for i,*_ in replay(R)}
 data={t['iid']:{k:v['files'] for k,v in t['arms'].items()} for t in map(json.loads,raw.splitlines()) if t['iid'] in ids}
 rows=[];d=Counter();extra=deep=nc=active=0
 for i,g,P,O in replay(R):
  U=data[i];F=U['F0_function'];A=[U[k] for k in sorted(U) if k[0] in ('A','B')]
  row=pick(F,A,O,P);a=row['arms'];active+=row['n']
  if set(a['full'])!=set(a['minus']):d[g]+=1
  pool=row['pool'];extra+=len(pool);v=len(set(pool)-set(P));deep+=v;nc+=v>0
  assert all(len(z)==len(set(z))==row['n'] and set(z)<=set(pool) for z in a.values())
  rows.append(dict(iid=i,**row))
 b=''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows).encode()
 Path('choices.jl').write_bytes(b)
 lock=dict(n=len(rows),digest=sha(b),active=active,diff=dict(d),extra=extra,beyond50=deep,questions_beyond50=nc,informative=active>=8 and sum(d.values())>=4 and len(d)==2)
 write('sealed.json',lock);print(lock)
def score(R):
 lock=json.load(open('sealed.json'));assert sha(Path('choices.jl').read_bytes())==lock['digest']
 X=load('choices.jl');truth=load(R/'truth.jl');out={}
 for i,s,P,O in replay(R):
  v=X[i];f=truth[i]['file'];k=v['n']
  W={a:set(O[:15-k]+z) for a,z in v['arms'].items()};W['original']=set(O)
  assert all(len(w)==15 for w in W.values())
  out[i]=dict(iid=i,split=s,hit={a:f in w for a,w in W.items()},diff={a:w!=W['full'] for a,w in W.items()},outside=f not in P,reach=f in v['pool'],k=k,beyond={a:len(w-set(P)-set(O)) for a,w in W.items()})
 def summary(ids):
  A=list(out[ids[0]]['hit']);h={a:{i for i in ids if out[i]['hit'][a]} for a in A}
  miss=set(ids)-h['original'];remote={i for i in ids if out[i]['outside']};reach={i for i in ids if out[i]['reach']};pairs={};act={i for i in ids if out[i]['k']}
  for c in A:
   if c=='full':continue
   w=h['full']-h[c];l=h[c]-h['full'];n=len(w)+len(l)
   p=min(1.,2*sum(math.comb(n,j) for j in range(min(len(w),len(l))+1))/2**n)
   pairs[c]=dict(gain=len(w),loss=len(l),different=sum(out[i]['diff'][c] for i in ids),wins=sorted(map(alias,w)),losses=sorted(map(alias,l)),p=p)
  return dict(n=len(ids),hit15={a:len(v) for a,v in h.items()},eligible_miss=len(reach&miss),eligible_remote_miss=len(reach&miss&remote),active_miss=len(reach&miss&act),active_remote_miss=len(reach&miss&remote&act),outside_hits={a:len(v&remote) for a,v in h.items()},pairs=pairs,seats=len(act),beyond50={a:sum(out[i]['beyond'][a] for i in ids) for a in A})
 r=dict(lock=lock,all=summary(list(out)))
 for s in ('discovery','audit'):r[s]=summary([i for i,v in out.items() if v['split']==s])
 r['drop']={repo:summary([i for i in out if i.split('__')[0]!=repo])['hit15'] for repo in sorted({i.split('__')[0] for i in out})}
 r['pass']=lock['informative'] and all(all(r[s]['hit15']['full']>v for k,v in r[s]['hit15'].items() if k!='full') for s in ('discovery','audit')) and all(x['full']==max(x.values()) for x in r['drop'].values())
 write('summary.json',r)
 Path('cases.jl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in out.values()))
 for s in ('all','discovery','audit'):
  a=r[s];print(s,a['seats'],a['hit15'],a['eligible_miss'],a['eligible_remote_miss'],a['active_miss'],a['active_remote_miss'],a['outside_hits'])
 for k in ('original','minus','rrf','votes','first','rank'):
  print(k,'gain',[i for i,v in out.items() if v['hit']['full'] and not v['hit'][k]],'loss',[i for i,v in out.items() if not v['hit']['full'] and v['hit'][k]])
 print('pass',r['pass'])
if __name__=='__main__':{'seal':seal,'score':score}[sys.argv[1]](*map(Path,sys.argv[2:]))
