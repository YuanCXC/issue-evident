"""Static extraction, problem-local ordinary terms, no target import."""
from ledger import *
import ast,tarfile,warnings,functools
warnings.filterwarnings('ignore',category=SyntaxWarning)
STOP=set('this that from with into have them should would could there about when what where then their were using uses only used will first other than which can within does some these those been before after also more each part here such whether make after over like most through given become example examples code result results true false none parameters returns return self args kwargs class type name method function optional default list dict value values string input error data object python attribute field parameter case expected current following behavior output source file test issue traceback version path line package environment description problem possible actual steps reproduce request please call called calls work works working documentation change format instead'.split())
camel=re.compile(r'([a-z0-9])([A-Z])');word=re.compile(r'[A-Za-z]{4,50}')
def words(s):
 return [x for x in word.findall(camel.sub(r'\1 \2',s).lower()) if x not in STOP]
@functools.lru_cache(150000)
def identifiers(n):return tuple(words(n))
def docstring(s):
 if not s:return (),None
 s=re.sub(r'\x60[^\x60]*\x60|https?://\S+|:[a-zA-Z]+:|\S+@\S+',' ',s)
 s=' '.join(l.strip() for l in s.splitlines() if l.strip() and not l.lstrip().startswith(('>>>','...','.. ',':','@','#')))
 prose=tuple(words(s))
 if len(prose)<6:return prose,None
 masked=re.sub(r'(\b[A-Z][a-z]*[A-Z]\w*\b|\b\w*_\w*\b|\b\w+(?=\()|\d+)',' X ',s)
 shape=' '.join(re.findall(r'[A-Za-z]+',masked.lower()))
 # Exact text, code-masked template, then all repeated seven-word runs.
 return prose,tuple({('raw',prose),('shape',shape)}|{('seq',prose[j:j+7]) for j in range(len(prose)-6)})
def implementation(f):
 tf=Counter(identifiers(f.name));stack=[f.args,*f.body]
 while stack:
  n=stack.pop()
  if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
  if isinstance(n,ast.Name):tf.update(identifiers(n.id))
  elif isinstance(n,ast.Attribute):tf.update(identifiers(n.attr))
  elif isinstance(n,ast.arg):tf.update(identifiers(n.arg))
  elif isinstance(n,ast.keyword) and n.arg:tf.update(identifiers(n.arg))
  stack.extend(ast.iter_child_nodes(n))
 return tf
def scan(b):
 text=b.decode('utf-8','replace')
 if 'def ' not in text and 'def\t' not in text:return {}
 if any(c in text for c in ('\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029')):return {}
 try:t=ast.parse(text)
 except (SyntaxError,ValueError,RecursionError):return {}
 v={};lines=text.splitlines()
 def visit(z,scope):
  if isinstance(z,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
   scope=(*scope,z.name)
   if not isinstance(z,ast.ClassDef):
    name='.'.join(scope)
    if name in v:v[name]=None
    else:
     start=z.lineno;end=min(start+7,z.end_lineno);ns=tuple(j for j in range(start,end+1) if lines[j-1].strip());excerpt='\n'.join(f'{j}: {lines[j-1]}' for j in ns)
     w,sig=docstring(ast.get_docstring(z,clean=False));tf=implementation(z);doc=frozenset(w);idf=frozenset(tf)
     v[name]=(start,z.end_lineno,ns,excerpt,tf,doc,sig,idf-doc,doc-idf,idf|doc)
  for u in ast.iter_child_nodes(z):visit(u,scope)
 visit(t,())
 return {k:w for k,w in v.items() if w is not None}
cache={}
def source(A,r):
 D={};size=0
 if len(cache)>2800:cache.clear()
 with tarfile.open(A/(r['iid']+'.tgz'),'r:gz') as z:
  for o in z:
   top,_,p=o.name.partition('/');assert top.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not o.isfile() or o.size>3000000 or not safe(p):continue
   size+=o.size;assert size<=180000000
   b=z.extractfile(o).read();s=hashlib.sha256(b).digest()
   if s not in cache:cache[s]=scan(b)
   for name,row in cache[s].items():D[p,name]=row
 return D
def scores(D,Q):
 N=len(D);un=Counter();impl=Counter();si=su=0
 for row in D.values():
  tf=row[4];impl.update(tf.keys()&Q);un.update(row[9]&Q);si+=max(1,sum(tf.values()));su+=max(1,sum(tf.values())+len(row[5]))
 avgi=si/N;avgu=su/N
 ui={w:math.log((N+1)/(j+.5)) for w,j in un.items()};ii={w:math.log((N+1)/(j+.5)) for w,j in impl.items()}
 sc={};rare={};ic={}
 for k,r in D.items():
  tf=r[4];sz=sum(tf.values());doc=r[5];K=1.2*(.25+.75*max(1,sz+len(doc))/avgu);L=1.2*(.25+.75*max(1,sz)/avgi)
  v=sorted(r[9]&Q)
  sc[k]=sum(ui[w]*(tf[w]+(w in doc))*2.2/(K+tf[w]+(w in doc)) for w in v)
  rare[k]=max((ui[w] for w in v),default=0.)
  ic[k]=sum(ii[w]*tf[w]*2.2/(L+tf[w]) for w in sorted(tf.keys()&Q))
 return sc,rare,ic
