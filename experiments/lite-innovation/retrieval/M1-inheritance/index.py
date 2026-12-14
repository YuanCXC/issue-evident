"""Static source index and two label-free, full-corpus file interventions."""
from pathlib import Path
import ast,collections,functools,gzip,hashlib,json,math,re,sys,tarfile,warnings
from collections import Counter,defaultdict
from importlib.util import resolve_name
warnings.filterwarnings('ignore',category=SyntaxWarning)
def load(f):return {r['iid']:r for r in map(json.loads,open(f))}
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
def excluded(p):
 b=p.rsplit('/',1)[-1]
 return bool(deny.search(p)) or b.startswith(('test_','conftest')) or b.endswith('_test.py')
skip=set('the and all any due string number already not boolean false true none for are with from that this other file code have does when would will could should bug problem issue can like expected behavior actual output current version display function method call into object class line self cls return import else statement python using use used but def pass while example set get value name list dict result type args kwargs str int float bool there here only new first second test code before instead option traceback error raise print which data time index same need both each after run where different now for too because some see also what then why pip install django sympy matplotlib sqlalchemy numpy pandas pytest models model view path module try about above below reported works exception documentation'.split())
tok=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*')
def words(txt):
 return [v.lower() for v in tok.findall(txt) if 3<=len(v)<=80 and v.lower() not in skip]
def dotted(x):
 a=[]
 while isinstance(x,ast.Attribute):a.append(x.attr);x=x.value
 if isinstance(x,ast.Name):a.append(x.id);return '.'.join(reversed(a))
 return ''
def info(txt):
 imp={};classes={}
 try:seq=ast.parse(txt).body
 except (ValueError,SyntaxError,RecursionError):seq=[]
 for x in seq:
  if isinstance(x,ast.ImportFrom):
   for a in x.names:
    if a.name!='*':imp[a.asname or a.name]=(x.level,x.module or '',a.name)
  if isinstance(x,ast.Import):
   for a in x.names:
    if a.asname:imp[a.asname]=(0,a.name,'')
  if not isinstance(x,ast.ClassDef):continue
  bases=[v for v in map(dotted,x.bases) if v]
  defs={n.name for n in x.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
  calls=set()
  for n in x.body:
   if not isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):continue
   for y in ast.walk(n):
    if not isinstance(y,ast.Call) or not isinstance(y.func,ast.Attribute):continue
    b=y.func.value;m=y.func.attr
    if isinstance(b,ast.Name) and b.id in ('self','cls') and m not in defs:calls.add(m)
    if isinstance(b,ast.Call) and isinstance(b.func,ast.Name) and b.func.id=='super':calls.add(m)
  classes[x.name]=(bases,defs,sorted(calls))
 lines=txt.splitlines(); chunks=[];cnt=Counter()
 for a in range(0,len(lines),20):
  w=words('\n'.join(lines[a:a+20]));cnt.update(w)
  if w:chunks.append(frozenset(w))
 return imp,classes,cnt,chunks
CACHE={}
def readsrc(archive,r):
 out={};size=0
 with tarfile.open(archive,'r:gz') as src:
  for f in src:
   prefix,_,p=f.name.partition('/');assert prefix.endswith('-'+r['commit']) and '..' not in p.split('/') and not p.startswith('/')
   if not f.isfile() or not p.endswith('.py') or excluded(p) or f.size>3000000:continue
   size+=f.size;assert size<180000000
   b=src.extractfile(f).read();h=hashlib.sha256(b).digest()
   if h not in CACHE:CACHE[h]=info(b.decode('utf8',errors='replace'))
   out[p]=CACHE[h]
 return out
def bases(archive):
 refs=defaultdict(set);mod={};method=defaultdict(set)
 for p,(aliases,defs,_,_) in archive.items():
  m=(p[:-12] if p.endswith('/__init__.py') else p[:-3]).replace('/','.')
  if m.startswith(('src.','lib.')):m=m.split('.',1)[1]
  mod[p]=m;refs[m].add(p)
  for name,(b,decl,calls) in defs.items():
   for member in decl:method[member].add(p)
 def resolve(p,s):
  visited=set()
  for _ in range(9):
   if (p,s) in visited:return None
   visited.add((p,s));head,_,tail=s.partition('.')
   if not tail and head in archive[p][1]:return (p,head)
   if head in archive[p][0]:
    level,m,n=archive[p][0][head]
    if level:
     pkg=mod[p] if p.endswith('/__init__.py') else mod[p].rpartition('.')[0]
     try:m=resolve_name('.'*level+m,pkg)
     except ImportError:return None
    s='.'.join(k for k in (m,n,tail) if k)
   name,_,sym=s.rpartition('.')
   if name not in refs or len(refs[name])!=1:return None
   p=next(iter(refs[name]));s=sym
  return None
 @functools.lru_cache(None)
 def parents(node):
  p,c=node
  return {v for b in archive[p][1][c][0] if (v:=resolve(p,b)) is not None}
 return parents,method
def byclass(C,ten,Q):
 parents,decl=bases(C);M=Counter();A=Counter();N=Counter();nc=0
 for p in ten:
  if p not in C:continue
  for cls,(b,defs,calls) in C[p][1].items():
   if not calls or not b:continue
   layers=[];seen={(p,cls)};layer=seen
   for depth in range(1,4):
    layer=set().union(*(parents(z) for z in layer))-seen
    if not layer:break
    layers.append(layer);seen|=layer
   if not layers:continue
   for name in calls:
    nc+=1;wt=2. if name.lower() in Q else 1.
    for f in decl[name]:N[f]+=wt
    for j,z in enumerate(layers,1):
     for f,c in sorted(z):A[f]+=wt/j
    for j,z in enumerate(layers,1):
     owners={f for f,c in z if name in C[f][1][c][1]}
     if not owners:continue
     if len(owners)==1:M[next(iter(owners))]+=wt/j
     break
 return [M,A,N],nc
def lexical(C,ten,Q):
 DF=Counter();length={}
 for p,(_,_,d,ch) in C.items():
  length[p]=sum(d.values()) or 1;DF.update(Q&d.keys())
 w={t:math.log(1+(len(C)-n+.5)/(n+.5)) for t,n in DF.items()}
 avg=sum(length.values())/len(length)
 unexplained=Q-set().union(*(set(C[p][2]) for p in ten if p in C))
 M=Counter();U=Counter();F=Counter();BM=Counter()
 for p,(_,_,d,ch) in C.items():
  BM[p]=sum(w[t]*d[t]*2.2/(d[t]+1.2*(.25+.75*length[p]/avg)) for t in sorted(Q&d.keys()))
  hit=d.keys()&unexplained
  F[p]=sum(w[t] for t in sorted(hit))
  if not Q&d.keys():continue
  for chunk in ch:
   a=Q&chunk;b=unexplained&chunk
   if len(b)>=2:M[p]=max(M[p],sum(w[t] for t in sorted(b)))
   if a:U[p]=max(U[p],sum(w[t] for t in sorted(a)))
 return [M,U,F],BM,len(unexplained)
def one(r,archives,packets):
 i=r['iid'];packet=json.load(gzip.open(packets/(i+'.json.gz')))
 assert packet['iid']==i and r['snapshot_id']==packet['snapshot_id']
 txt=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue'];Q=set(words(txt));C=readsrc(archives/(i+'.tgz'),r)
 ten=r['rank'][:10];old=ten+r['extra'];assert len(set(old))==15
 order={p:k for k,p in enumerate(r['rank'],1)}
 group,callcount=byclass(C,ten,Q);seg,bm,unexplained=lexical(C,ten,Q)
 free=set(C)-set(old);normal=sorted(free,key=lambda p:(-bm[p],order.get(p,99999),p))
 assert len(normal)>=2
 rank=sorted(free,key=lambda p:(order.get(p,99999),-bm[p],p))
 def decide(values):
  # Ties and any necessary backfill use the same BM25 reference order.
  def ranker(score):return sorted(normal,key=lambda p:-score[p])
  scores=values[0];n=min(2,sum(scores[p]>0 for p in free))
  return dict(n=n,unseen=sum(scores[p]>0 and p not in order for p in free),arms={k:ranker(v)[:n] for k,v in zip(('full','minus','alt'),values)}|{'bm25':normal[:n],'rank':rank[:n]})
 return dict(iid=i,npy=len(C),queries=len(Q),uncovered=unexplained,baseCalls=callcount,M1=decide(group),M2=decide(seg))
def main(src,packets,workers,j):
 rows=load(src/'cases.jl');assert len(rows)==263
 out=Path('stage-'+str(j)+'.jl')
 old=load(out) if out.exists() else {}
 for k,i in enumerate(sorted(rows)):
  if k%workers!=j or i in old:continue
  r={p:rows[i][p] for p in ('iid','commit','snapshot_id','rank','extra')}
  if len(CACHE)>6000:CACHE.clear()
  z=one(r,src,packets)
  with out.open('a') as f:f.write(json.dumps(z,sort_keys=True,separators=(',',':'))+'\n')
  print(i,z['npy'],z['M1']['n'],z['M2']['n'],flush=True)
if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]))
