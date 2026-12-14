"""Match only user-provided text already in the benchmark record to static code. No execution."""
import ast,gzip,re,sys,hashlib,json,tarfile,warnings,math
from collections import Counter,defaultdict
from pathlib import Path
warnings.filterwarnings('ignore',category=SyntaxWarning)
def load(p):return {x['iid']:x for x in map(json.loads,Path(p).read_text().splitlines())}
def sha(b):return hashlib.sha256(b).hexdigest()
def alias(i):return sha(('Lite-M:'+i).encode())[:12]
def save(p,v):Path(p).write_text(json.dumps(v,sort_keys=True,indent=2)+'\n')
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
def reject(p):
 b=p.rsplit('/',1)[-1];return deny.search(p) or b.startswith(('test_','conftest')) or b.endswith('_test.py')
frame=re.compile(r"""(?m)^[ \t]*File ['"]([^'"\r\n]{1,300}\.py)['"], line (\d{1,9}), in (\w+)""")
def read_archive(r,src,frames):
 tails={tuple(f[0][-2:]) for f in frames if len(f[0])>=2};by=defaultdict(dict)
 with tarfile.open(src/(r['iid']+'.tgz'),'r:gz') as z:
  for f in z:
   top,_,p=f.name.partition('/');assert top.endswith('-'+r['commit']) and '..' not in p.split('/') and not p.startswith('/')
   if not f.isfile() or not p.endswith('.py') or reject(p) or f.size>3000000:continue
   suffix=tuple(p.split('/')[-2:])
   if suffix not in tails:continue
   by[suffix][p]=z.extractfile(f).read().decode('utf8',errors='replace')
 seen={}
 def resolve(parts,line,name):
  paths=by[tuple(parts[-2:])]
  def same(p):
   n=0
   for a,b in zip(reversed(parts),reversed(p.split('/'))):
    if a!=b:break
    n+=1
   return n
  overlap={p:same(p) for p in paths};best=max(overlap.values(),default=0)
  winners=[p for p,v in overlap.items() if v==best and v>=2]
  if len(winners)!=1:return (None,None,False)
  p=winners[0]
  if p not in seen:
   try:seen[p]=[v for v in ast.walk(ast.parse(paths[p])) if isinstance(v,(ast.FunctionDef,ast.AsyncFunctionDef))]
   except (SyntaxError,RecursionError,ValueError):seen[p]=[]
  matches=[fn for fn in seen[p] if fn.name==name]
  linehit=[fn for fn in matches if fn.lineno<=line<=fn.end_lineno]
  fn=linehit[0] if len(linehit)==1 else matches[0] if len(matches)==1 else None
  if not fn:return (p,None,False)
  calls={getattr(v.func,'id',getattr(v.func,'attr','')) for v in ast.walk(fn) if isinstance(v,ast.Call)}
  return (p,calls,bool(linehit))
 return [resolve(*f) for f in frames]
def decide(r,q,src):
 parts=list(frame.finditer(q))
 frames=[(m[1].replace('\\','/').split('/'),int(m[2]),m[3]) for m in parts]
 matches=read_archive(r,src,frames) if frames else []
 old=set(r['rank'][:10]+r['extra']);edges=Counter()
 for j in range(len(matches)-1):
  if q[parts[j].end():parts[j+1].start()].count('\n')>2:continue
  if matches[j][1] is not None and matches[j+1][1] is not None and frames[j+1][2] in matches[j][1]:
   edges[j]+=1;edges[j+1]+=1
 raw=[j for j,(p,c,h) in enumerate(matches) if p and p not in old]
 named=[j for j in raw if matches[j][1] is not None]
 tied=[j for j in named if edges[j]]
 n=int(bool(tied));pool=sorted({matches[j][0] for j in raw})
 rank={f:j for j,f in enumerate(r['rank'])}
 arms={k:[] for k in ('full','minus','deep','early','rank')}
 if n:
  idx=dict(full=max(tied,key=lambda j:(edges[j],matches[j][2],j)),minus=max(named,key=lambda j:(matches[j][2],j)),deep=max(raw),early=min(raw),rank=min(raw,key=lambda j:(rank.get(matches[j][0],9999),-j)))
  for k,j in idx.items():arms[k]=[matches[j][0]]
 stats=dict(frames=len(frames),has_frame=int(bool(frames)),several=int(len(frames)>1),local=int(any(p for p,c,h in matches)),any_edge=int(bool(edges)),outside_old=int(bool(raw)),beyond50=int(any(p not in rank for p in pool)),named=int(bool(named)),active=n)
 return dict(iid=r['iid'],stats=stats,n=n,pool=pool,arms=arms)
def meta(R):
 P,T,V=(load(R/f) for f in ('pool.jl','imports.jl','cross.jl'));assert len(V)==263
 return {i:(P[i]['split'],P[i]['files'],P[i]['files'][:10]+T[i]['extra']) for i in sorted(V)}
def seal(R,src,packets):
 for l in Path('lock.sha256').read_text().splitlines():
  h,k=l.split();assert sha(Path(k).read_bytes())==h
 S=load(src/'cases.jl');U=meta(R);assert U.keys()==S.keys()
 rows=[];c=Counter();d=Counter()
 for i,(s,P,O) in U.items():
  r={k:S[i][k] for k in ('iid','snapshot_id','commit','rank','extra')};assert P==r['rank'] and O==P[:10]+r['extra']
  packet=json.load(gzip.open(packets/(i+'.json.gz')));assert packet['iid']==i and packet['snapshot_id']==r['snapshot_id']
  q=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue']
  t=decide(r,q,src);c.update(t['stats']);rows.append(t)
  if t['arms']['full']!=t['arms']['minus']:d[s]+=1
 b=''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows).encode();Path('decisions.jl').write_bytes(b)
 v=dict(digest=sha(b),n=len(S),stats=dict(c),diff=dict(d),informative=c['active']>=8 and sum(d.values())>=4 and len(d)==2)
 save('sealed.json',v);print(v)
def score(R):
 S=json.load(open('sealed.json'));assert sha(Path('decisions.jl').read_bytes())==S['digest']
 X=load('decisions.jl');Y=load(R/'truth.jl');U=meta(R);assert X.keys()==U.keys()
 table={}
 for i,(s,P,O) in U.items():
  t=X[i];g=Y[i]['file'];k=t['n']
  W={k1:set(O[:15-k]+b) for k1,b in t['arms'].items()};W['original']=set(O)
  assert all(len(z)==15 for z in W.values())
  table[i]=dict(iid=i,split=s,active=k,reach=g in t['pool'],outside=g not in P,hit={a:g in w for a,w in W.items()},diff={a:w!=W['full'] for a,w in W.items()})
 def block(ids):
  keys=table[ids[0]]['hit'];out={a:{i for i in ids if table[i]['hit'][a]} for a in keys};pairs={}
  for a in keys:
   if a=='full':continue
   w=out['full']-out[a];l=out[a]-out['full'];n=len(w)+len(l)
   pairs[a]=dict(gain=len(w),loss=len(l),wins=sorted(map(alias,w)),losses=sorted(map(alias,l)),different=sum(table[i]['diff'][a] for i in ids),p=min(1.,2*sum(math.comb(n,j) for j in range(min(len(w),len(l))+1))/2**n))
  return dict(n=len(ids),hits={k:len(v) for k,v in out.items()},active=sum(table[i]['active'] for i in ids),reachable=sum(table[i]['reach'] for i in ids),reachable_outside=sum(table[i]['reach'] and table[i]['outside'] for i in ids),pairs=pairs)
 report=dict(lock=S,all=block(list(U)))
 for p in ('discovery','audit'):report[p]=block([i for i in U if U[i][0]==p])
 report['drop']={r:block([i for i in U if i.split('__')[0]!=r])['hits'] for r in sorted({i.split('__')[0] for i in U})}
 report['screen']=S['informative'] and all(all(report[s]['hits']['full']>v for k,v in report[s]['hits'].items() if k!='full') for s in ('discovery','audit')) and all(v['full']==max(v.values()) for v in report['drop'].values())
 save('summary.json',report);Path('cases.jl').write_text(''.join(json.dumps(x,sort_keys=True)+'\n' for x in table.values()))
 for p in ('all','discovery','audit'):print(p,report[p]['hits'],report[p]['active'],report[p]['reachable'],report[p]['reachable_outside'])
 print('screen',report['screen'])
if __name__=='__main__':{'seal':seal,'score':score}[sys.argv[1]](*map(Path,sys.argv[2:]))
