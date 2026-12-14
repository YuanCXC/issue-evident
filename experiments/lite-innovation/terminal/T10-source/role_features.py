"""Local, read-only T10 projection for the predeclared safe subset. No source outputs."""
import hashlib
import warnings,ast,tarfile,io,tokenize,collections,keyword,re,gzip
from collections import Counter,defaultdict
warnings.filterwarnings('ignore',category=SyntaxWarning)
UNITS=(ast.FunctionDef,ast.AsyncFunctionDef); STOP=(*UNITS,ast.ClassDef,ast.Lambda)
NONWORD={s.lower()for s in keyword.kwlist}|set('self cls args kwargs true false none class super name value values output data object string val key new old get list str set len tuple dict type default format order int item index first last code name model file error line any all bool float path normal main err shape result array response python print method call example test join form type size next field return function project using returns from with into these that when what for have this can not the bug use issue attribute based mode custom current expected input kwargs module function instance list update will argument would using default'.split())
ident=re.compile(r'[A-Za-z_]\w*',re.ASCII);exctype=re.compile(r'\b(?:[A-Z]\w*(?:Error|Warning|Exception)|Exception|StopIteration)\b')
def normalized(w):return w.lower().strip('_')
def words(s):return {normalized(t)for t in ident.findall(s)if len(normalized(t))>=3 and normalized(t)not in NONWORD}
def trigrams(s):
 w=[t.lower()for t in re.findall(r'[A-Za-z_]+',s)];return {tuple(t)for t in zip(w,w[1:],w[2:])if sum(map(len,t))>=12}
def cleanwalk(n):
 if n is None or isinstance(n,STOP):return
 yield n
 for t in ast.iter_child_nodes(n):yield from cleanwalk(t)
def entries(body):
 for z in body:
  if isinstance(z,ast.Expr)and isinstance(z.value,ast.Constant)and isinstance(z.value.value,str):continue
  yield from cleanwalk(z)
def term(n):
 if isinstance(n,ast.Name):return n.id
 if isinstance(n,ast.Attribute):return n.attr
 if isinstance(n,ast.keyword)and n.arg:return n.arg
 return ''
def identifiers(ns):return {normalized(term(n))for n in ns if term(n)}
def localtargets(n):
 if isinstance(n,ast.Name):return [n.id]
 if isinstance(n,(ast.List,ast.Tuple)):return [q for z in n.elts for q in localtargets(z)]
 return []
def fn_signature(node,Q,exc,text):
 nodes=list(entries(node.body));lex=identifiers(nodes)&Q;direct=set();derive=set();exit_seen=False
 exceptions={term(x) for x in nodes if term(x)in exc}
 lit=set()
 for a in nodes:
  if isinstance(a,ast.Constant) and isinstance(a.value,str):lit|=trigrams(a.value)&text
  if isinstance(a,ast.ExceptHandler)and a.type is not None:exceptions|={term(b)for b in cleanwalk(a.type) if term(b)in exc}
 produced=set();msg=set(); defs=defaultdict(list)
 for a in nodes:
  if isinstance(a,ast.Assign):
   for t in a.targets:
    for k in localtargets(t):defs[k].append((a.end_lineno,a.value))
  elif isinstance(a,ast.AnnAssign)and a.value is not None:
   for k in localtargets(a.target):defs[k].append((a.end_lineno,a.value))
  v=None
  if isinstance(a,ast.Raise):v=a.exc
  if isinstance(a,ast.Call)and term(a.func)=='warn':v=a
  if v is not None:
   thrown=v.func if isinstance(v,ast.Call)else v
   if term(thrown)in exc:produced.add(term(thrown))
   if isinstance(v,ast.Call) and term(v.func)=='warn':
    for z in [*v.args[1:2],*(x.value for x in v.keywords if x.arg=='category')]:
     if term(z)in exc:produced.add(term(z))
   for z in cleanwalk(v):
    if isinstance(z,ast.Constant)and isinstance(z.value,str):msg|=trigrams(z.value)&text
 for a in nodes:
  if not isinstance(a,(ast.Return,ast.Yield,ast.YieldFrom)) or a.value is None:continue
  exit_seen=True
  ys=list(cleanwalk(a.value));direct|=identifiers(ys)&Q
  for z in ys:
   if isinstance(z,ast.Name) and isinstance(z.ctx,ast.Load) and len(defs[z.id])==1:
    line,w=defs[z.id][0]
    if line<a.lineno:derive|=identifiers(cleanwalk(w))&Q
 assert direct|derive<=lex and produced<=exceptions and msg<=lit
 return lex,direct,derive-direct,len(exceptions),len(lit),len(produced),len(msg),int(exit_seen)
def bind_source(b):
 text=b.decode(tokenize.detect_encoding(io.BytesIO(b).readline)[0])
 db=defaultdict(list)
 def index(n,prefix=''):
  for c in ast.iter_child_nodes(n):
   if isinstance(c,(*UNITS,ast.ClassDef)):
    k=prefix+c.name
    if isinstance(c,UNITS):db[k].append(c)
    index(c,k+'.')
   else:index(c,prefix)
 index(ast.parse(text));return db
