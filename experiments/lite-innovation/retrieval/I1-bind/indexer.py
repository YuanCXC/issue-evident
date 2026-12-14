"""Pre-fix definitions. Static AST only, no code execution or label fields."""
import ast,tarfile,textwrap,functools,warnings
from ledger import *
warnings.filterwarnings('ignore',category=SyntaxWarning)
warnings.filterwarnings('ignore',category=DeprecationWarning)
def blocks(q):
 for b in re.findall(r'\x60\x60\x60(?:python|py|pycon)?[ \t]*\n(.*?)\x60\x60\x60',q,re.DOTALL|re.I):
  yield textwrap.dedent(b)
 buf=[]
 for l in q.splitlines():
  x=l.strip()
  if re.match(r'^(?:>>>|\.\.\.) ',x):buf.append(x[4:]);continue
  if re.match(r'^(?:\w+\s*=|[A-Za-z_][\w.]*\(|from [a-z_]+|import [a-z_]+|assert )',x) and len(x)<1000:
   buf.append(x);continue
  if buf:yield '\n'.join(buf);buf=[]
 if buf:yield '\n'.join(buf)
def calls(q):
 idx=defaultdict(set)
 for txt in blocks(q):
  if len(txt)>80000:continue
  try:tree=ast.parse(txt)
  except (SyntaxError,ValueError,RecursionError):continue
  for z in ast.walk(tree):
   if not isinstance(z,ast.Call):continue
   if isinstance(z.func,ast.Name):name=z.func.id
   elif isinstance(z.func,ast.Attribute):name=z.func.attr
   else:continue
   if not (z.args or z.keywords) or any(isinstance(a,ast.Starred) for a in z.args) or any(x.arg is None for x in z.keywords):continue
   kw=tuple(sorted(x.arg for x in z.keywords))
   if len(kw)==len(set(kw)):idx[name].add((len(z.args),kw))
 return idx
def signature(fn):
 a=fn.args;pos=tuple(v.arg for v in a.posonlyargs+a.args);po=len(a.posonlyargs)
 need=len(pos)-len(a.defaults)
 if pos and pos[0] in ('self','cls'):
  pos=pos[1:];need=max(0,need-1);po=max(0,po-1)
 kw=frozenset(v.arg for v in a.kwonlyargs)
 req=frozenset(v.arg for v,d in zip(a.kwonlyargs,a.kw_defaults) if d is None)
 return pos,po,need,kw,req,bool(a.vararg),bool(a.kwarg)
def compatible(s,c):
 pos,po,need,kw,req,v,w=s;n,keys=c;K=set(keys)
 if not v and n>len(pos):return False
 if n<min(po,need) or not set(pos[n:need])<=K or not req<=K:return False
 if K.intersection(pos[po:n]):return False
 return bool(w or K<=kw.union(pos[po:]))
token=re.compile('[A-Za-z_][A-Za-z0-9_]*')
Camel=re.compile(r'([a-z0-9])([A-Z])')
def words(txt):
 for s in token.findall(txt):
  if len(s)>90 or len(s)<2:continue
  s2=s.lower();yield s2
  for w in Camel.sub(r'\1_\2',s).lower().split('_'):
   if len(w)>1 and w!=s2:yield w
def scan(b):
 text=b.decode('utf-8','replace')
 if 'def ' not in text and 'def\t' not in text:return {},0,0
 try:tree=ast.parse(text)
 except (SyntaxError,ValueError,RecursionError):return {},1,0
 result={};lines=text.splitlines();duplicates=0
 if any(c in text for c in ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")):return {},1,0
 def walk(z,scope):
  nonlocal duplicates
  if isinstance(z,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
   if not isinstance(z,ast.ClassDef):
    name='.'.join((*scope,z.name))
    if name in result:
     result[name]=None;duplicates+=1
    else:
     lo=z.lineno;hi=min(lo+7,z.end_lineno);nums=tuple(n for n in range(lo,hi+1) if lines[n-1].strip())
     snippet='\n'.join(f'{n}: {lines[n-1]}' for n in nums)
     who=scope[-1] if z.name=='__init__' and scope else z.name
     tf=Counter(words(name+' '+name+' '+snippet))
     result[name]=(lo,hi,nums,snippet,who,signature(z),tf,max(1,sum(tf.values())),z.end_lineno)
   scope=(*scope,z.name)
  for v in ast.iter_child_nodes(z):walk(v,scope)
 walk(tree,())
 return {k:v for k,v in result.items() if v is not None},0,duplicates
cache={}
def source(A,r):
 D={};counts=Counter();size=0
 if len(cache)>3800:cache.clear()
 with tarfile.open(A/(r['iid']+'.tgz'),'r:gz') as z:
  for o in z:
   prefix,_,p=o.name.partition('/');assert prefix.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not o.isfile() or not safe(p) or o.size>3000000:continue
   size+=o.size;assert size<=180000000
   b=z.extractfile(o).read();h=hashlib.sha256(b).digest()
   if h not in cache:cache[h]=scan(b)
   v,fail,dups=cache[h];counts.update(dict(files=1,errors=fail,duplicates=dups,functions=len(v)))
   for n,u in v.items():D[p,n]=u
 return D,dict(counts)
def lexical(D,q):
 Q=set(words(q));N=len(D);assert N>0
 df=Counter(w for v in D.values() for w in v[6].keys()&Q)
 idf={w:math.log((N+1)/(n+.5)) for w,n in df.items()}
 avg=sum(v[7] for v in D.values())/N
 def score(v):
  tf=v[6];k=1.2*(.25+.75*v[7]/avg)
  return sum(idf[w]*tf[w]*2.2/(tf[w]+k) for w in sorted(tf.keys()&Q))
 return {k:score(v) for k,v in D.items()}
def render(D,k,identifier):
 lo,hi,nums,snip,*_=D[k]
 return dict(key=k,id=identifier,ranges=[[lo,hi]],source_lines=list(nums),text=f'{identifier} {k[0]}::{k[1]}\n{snip}\n\n')
