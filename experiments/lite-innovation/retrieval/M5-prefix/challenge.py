"""Head-gap closure on a coupled grid of alternative retrieval routes."""
import sys,itertools,json,hashlib,math
from collections import Counter
from pathlib import Path
def sha(b):return hashlib.sha256(b).hexdigest()
def alias(i):return sha(('Lite-M:'+i).encode())[:12]
def save(p,z):Path(p).write_text(json.dumps(z,sort_keys=True,indent=2)+'\n')
def read(R,f):
 n=R/f
 assert sha(n.read_bytes())==next(l.split()[0] for l in (R/'manifest.sha256').read_text().splitlines() if l.split()[1]==f)
 return {r['iid']:r for r in map(json.loads,n.read_text().splitlines())}
def data(R):
 P,V,A=(read(R,f) for f in ('pool.jl','views.jl','imports.jl'))
 assert len(V)==263 and V.keys()==read(R,'cross.jl').keys()
 for i,t in sorted(V.items()):
  old=P[i]['files'][:10]+A[i]['extra'];assert len(set(old))==len(old)==15 and not P[i]['skip']
  F=t['files'];assert len(set(F))==len(F)==len(t['x'])
  T=[[s[0][j] for s in t['x']] for j in range(9)]
  assert all(sorted(k for k in row if k)==list(range(1,11)) for row in T)
  yield i,P[i]['split'],old,P[i]['files'],F,T
def choose(old,rank,F,T):
 pool=[j for j,p in enumerate(F) if p not in old];k=min(2,len(pool));kept=set(old[:15-k])
 orders=[[v.index(z) for z in range(1,11)] for v in T]
 kmask={l for l,p in enumerate(F) if p in kept}
 def rr(j):return sum(2520//v[j] for v in T if v[j])
 def order(t):return sorted(pool,key=lambda j:(t(j),-rr(j),j))[:k]
 def objective(a):
  u=kmask|set(a);prefix=[next((h for h,j in enumerate(seq) if j not in u),10) for seq in orders]
  counts=[sum(j in u for j in seq) for seq in orders]
  return tuple(sorted(prefix)),sum(prefix),tuple(sorted(counts)),sum(map(rr,a))
 allpairs=[(a,objective(a)) for a in itertools.combinations(pool,k)]
 arms={name:list(max(allpairs,key=lambda t:(t[1][j],t[1][3]))[0]) for j,name in enumerate(('full','minus','counts'))}
 arms.update(rrf=order(lambda j:0),votes=order(lambda j:-sum(bool(v[j]) for v in T)),best=order(lambda j:min(v[j] for v in T if v[j])),union=order(lambda j:T[1][j] or 999),rank=order(lambda j:rank.index(F[j]) if F[j] in rank else 999))
 assert all(len(set(z))==len(z)==k and set(z)<=set(pool) for z in arms.values())
 return dict(arms={a:sorted(z) for a,z in arms.items()},n=k,pool=pool)
def prepare(R):
 assert all(sha(Path(f).read_bytes())==h for h,f in (l.split() for l in Path('lock.sha256').read_text().splitlines()))
 rows=[];d=Counter();extra=0;deep=0;cases=0
 for i,s,old,rank,F,T in data(R):
  v=choose(old,rank,F,T);rows.append(dict(iid=i,**v))
  if v['arms']['full']!=v['arms']['minus']:d[s]+=1
  extra+=len(v['pool']);m=sum(F[j] not in rank for j in v['pool']);deep+=m;cases+=int(m>0)
 raw=''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows).encode()
 Path('choices.jl').write_bytes(raw)
 lock=dict(n=len(rows),digest=sha(raw),diff=dict(d),extra=extra,beyond50=deep,questions_beyond50=cases);save('sealed.json',lock);print(lock)
def score(R):
 b=Path('choices.jl').read_bytes();lock=json.load(open('sealed.json'));assert sha(b)==lock['digest']
 rows={r['iid']:r for r in map(json.loads,b.splitlines())};G=read(R,'truth.jl');out={}
 for i,s,old,rank,F,T in data(R):
  v=rows[i];f=G[i]['file'];k=v['n']
  W={a:set(old[:15-k]+[F[j] for j in z]) for a,z in v['arms'].items()};W['original']=set(old);assert all(len(u)==15 for u in W.values())
  out[i]=dict(iid=i,split=s,hit={a:f in w for a,w in W.items()},diff={a:w!=W['full'] for a,w in W.items()},outside=f not in rank,reach=f in [F[j] for j in v['pool']],k=k,beyond={a:len(w-set(rank)-set(old)) for a,w in W.items()})
 def summary(ids):
  A=list(out[ids[0]]['hit'])
  h={a:{i for i in ids if out[i]['hit'][a]} for a in A}
  miss=set(ids)-h['original'];remote={i for i in ids if out[i]['outside']};reach={i for i in ids if out[i]['reach']};pairs={}
  for c in A:
   if c=='full':continue
   w=h['full']-h[c];l=h[c]-h['full'];n=len(w)+len(l)
   p=min(1.,2*sum(math.comb(n,j) for j in range(min(len(w),len(l))+1))/2**n)
   pairs[c]=dict(gain=len(w),loss=len(l),different=sum(out[i]['diff'][c] for i in ids),wins=sorted(map(alias,w)),losses=sorted(map(alias,l)),p=p)
  return dict(n=len(ids),hit15={a:len(v) for a,v in h.items()},eligible_miss=len(reach&miss),eligible_remote_miss=len(reach&miss&remote),outside_hits={a:len(v&remote) for a,v in h.items()},pairs=pairs,seats=sum(out[i]['k'] for i in ids),beyond50={a:sum(out[i]['beyond'][a] for i in ids) for a in A})
 r=dict(lock=lock,all=summary(list(out)))
 for s in ('discovery','audit'):r[s]=summary([i for i,v in out.items() if v['split']==s])
 r['drop']={repo:summary([i for i in out if i.split('__')[0]!=repo])['hit15'] for repo in sorted({i.split('__')[0] for i in out})}
 r['pass']=all(lock['diff'].get(s,0)>=4 and all(r[s]['hit15']['full']>v for k,v in r[s]['hit15'].items() if k!='full') for s in ('discovery','audit')) and all(x['full']==max(x.values()) for x in r['drop'].values())
 save('summary.json',r)
 Path('cases.jl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in out.values()))
 for s in ('all','discovery','audit'):
  a=r[s];print(s,a['hit15'],a['eligible_miss'],a['eligible_remote_miss'],a['outside_hits'])
 for k in ('original','minus','rrf','votes'):
  print(k,'gain',[i for i,v in out.items() if v['hit']['full'] and not v['hit'][k]],'loss',[i for i,v in out.items() if not v['hit']['full'] and v['hit'][k]])
 print('pass',r['pass'])
if __name__=='__main__':
 {'seal':prepare,'score':score}[sys.argv[1]](Path(sys.argv[2]))
