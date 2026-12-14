"""Pre-fix documentation witness extraction. No untrusted imports or execution."""
import ast,collections,functools,gzip,hashlib,json,math,re,sys,tarfile,time,warnings
from importlib.util import resolve_name
from pathlib import Path
from collections import Counter,defaultdict
warnings.filterwarnings('ignore',category=SyntaxWarning)
def read(path):
 return {r['iid']:r for r in map(json.loads,open(path))}
deny=re.compile(r'(?i)(?:^|/)(?:changelog\w*|change[s_]\w*|whatsnew|release\w*|security|auth|csrf|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations)(?:/|[.\-_]|$)')
risk=re.compile(r'(?i)\b(?:exploit|csrf|rce|xss|injection|cve|vulnerab\w*|security|credential\w*|malicious|denial.of.service)\b')
stop=set('the a an and or of to in is it for on be with this that as at by from but not are was were when which would should could can will if then than there these those we you such also only some any all no self none true false return def class import print else while try except pass raise assert do does has any how under use example default object method function module see please missing tests new error python file line issue code into using also same reference section problem documentation doc docs used version added value result data given other following current outputs works actual expected support include returns instance next here names option link type name model field api'.split())
def terms(text):
 return tuple(t for t in re.findall(r'[a-z][a-z0-9]+',re.sub(r'([a-z])([A-Z])',r'\1 \2',text).lower()) if len(t)>2 and t not in stop)
directive=re.compile(r'^\s*\.\.\s*(?:py:)?(currentmodule|module|automodule|automodapi|autoclass|autofunction|automethod|class|function|method|attribute|autodata|data|exception)::\s*~?([A-Za-z_][.\w]*)')
inline=re.compile(r':(?:py:)?(?:func|class|meth|mod|attr|exc|data):\x60[.~!]*([A-Za-z_][.\w]+)')
def excerpts(text):
 lines=text.splitlines();current=''
 for j,l in enumerate(lines):
  m=directive.match(l);refs=[]
  if m:
   k,n=m.groups()
   if k in ('currentmodule','module','automodule','automodapi'):current=n
   if k!='currentmodule':refs.append(n)
  refs.extend(inline.findall(l))
  if not refs:continue
  context=' '.join(lines[max(0,j-2):j+6])[:1500]
  if risk.search(context):continue
  for name in sorted(set(refs)):
   if name:
    yield current,name.rstrip('.'),tuple(sorted(set(terms(context))))
def process_module(text):
 info=set();aliases={}
 try:r=ast.parse(text)
 except (ValueError,SyntaxError,RecursionError):return info,aliases
 for x in r.body:
  if isinstance(x,(ast.ClassDef,ast.AsyncFunctionDef,ast.FunctionDef)):info.add(x.name)
  if isinstance(x,ast.ImportFrom) and x.module!='__future__':
   for a in x.names:
    if a.name!='*':aliases[a.asname or a.name]=(x.level,x.module or '',a.name)
  if isinstance(x,ast.Import):
   for a in x.names:
    if a.asname:aliases[a.asname]=(0,a.name,'')
 return info,aliases
cache={}
def unpack(r,archive):
 py={};docs=[];size=0
 with tarfile.open(archive,'r:gz') as tar:
  for v in tar:
   prefix,_,p=v.name.partition('/')
   assert prefix.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not v.isfile() or v.size>3000000 or deny.search(p):continue
   code=p.endswith('.py');doc=p.lower().endswith(('.rst','.txt','.md')) and p.split('/')[0].lower() in {'docs','doc','documentation'}
   if not code and not doc:continue
   size+=v.size;assert size<180000000
   raw=tar.extractfile(v).read();key=('py' if code else 'doc',hashlib.sha256(raw).digest())
   if key not in cache:
    text=raw.decode('utf-8',errors='replace')
    cache[key]=process_module(text) if code else list(excerpts(text))
   if code:py[p]=cache[key]
   else:docs.extend(cache[key])
 return py,docs
def index(py):
 paths=defaultdict(set);byname=defaultdict(set);mod={}
 for p,(symbols,imports) in py.items():
  m=(p[:-12] if p.endswith('/__init__.py') else p[:-3]).replace('/','.')
  if m.startswith(('src.','lib.')):m=m.split('.',1)[1]
  mod[p]=m;paths[m].add(p)
  for n in symbols:byname[n].add(p)
 def owner(api):
  a=api.split('.')
  for j in range(len(a),0,-1):
   key='.'.join(a[:j]);matches=paths.get(key,())
   if len(matches)==1:return next(iter(matches)),a[j:]
  return None,[]
 @functools.lru_cache(None)
 def resolve(api):
  p,rest=owner(api);origin=p
  if not p:return None,None
  seen=set()
  while rest and (p,rest[0]) not in seen and len(seen)<8:
   token=rest[0];seen.add((p,token))
   defs,aliases=py[p]
   if token in defs or token not in aliases:break
   level,name,sym=aliases[token]
   if level:
    pkg=mod[p] if p.endswith('/__init__.py') else mod[p].rpartition('.')[0]
    try:name=resolve_name('.'*level+name,pkg)
    except ImportError:break
   full='.'.join(k for k in [name,sym,*rest[1:]] if k);nextp,nextrest=owner(full)
   if not nextp:break
   p,rest=nextp,nextrest
  return origin,p
 def lookup(cur,n):
  choices=[n]
  if cur and n!=cur and not n.startswith(cur+'.'):choices.insert(0,cur+'.'+n)
  for full in choices:
   if full.startswith(cur+'.'+cur.split('.')[0]+'.'):continue
   o,p=resolve(full)
   if o:
    matches=byname.get(n.split('.')[-1],())
    return full,o,p,next(iter(matches)) if len(matches)==1 else None
  return None
 return lookup
def extract(r,archive,packet):
 py,docs=unpack(r,archive);lookup=index(py);FS=r['rank'];seen=[]
 for cur,n,t in docs:
  hit=lookup(cur,n)
  if not hit:continue
  full,o,p,l=hit;A=set(terms(full));seen.append((full,o,p,l,t,tuple(w for w in t if w not in A)))
 doccount=len(docs);del docs
 z=json.load(gzip.open(packet));assert z['iid']==r['iid'] and z['snapshot_id']==r['snapshot_id']
 issue=json.loads(z['terminal_prefix'].split('\n',1)[1])['issue'];query=set(terms(issue))
 # Binary BM25-like IDF scores. Only top 24 positive documentary witnesses per pass.
 def retrieve(slot):
  freq=Counter(w for row in seen for w in row[slot] if w in query)
  ht={w:math.log((1+len(seen))/(.5+c)) for w,c in freq.items()}
  def val(row):return sum(ht.get(w,0.) for w in row[slot])/math.sqrt(5+len(row[slot]))
  return sorted([(score,j) for j,row in enumerate(seen) if (score:=val(row))>0],key=lambda x:(-x[0],x[1]))[:24]
 clean=retrieve(5);normal=retrieve(4)
 docs=[(seen[j][2],seen[j][3]) for v,j in normal]
 return docs
