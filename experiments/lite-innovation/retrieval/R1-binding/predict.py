"""R1. Only read pre-fix archives, no evaluation labels. Python 3.10+."""
import ast,collections,hashlib,gzip,json,keyword,math,os,re,sys,tarfile,warnings
from collections import defaultdict,Counter
from importlib.util import resolve_name
from pathlib import Path as P
warnings.simplefilter('ignore',SyntaxWarning)
def sha(b): return hashlib.sha256(b).hexdigest()
def read(path):return {r['iid']:r for r in map(json.loads,open(path))}
STOP=set(keyword.kwlist)|set('self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following'.split())
def words(s):
 return {t for t in re.findall(r'[a-z][a-z0-9]+',re.sub(r'([a-z])([A-Z])',r'\1 \2',s).lower()) if len(t)>2 and t not in STOP}
def module(p):return (p[:-12] if p.endswith('/__init__.py') else p[:-3]).replace('/','.')
def snapshot(r,archive):
 seen=set();src={};nbytes=0
 with tarfile.open(archive,'r:gz') as bundle:
  for f in bundle:
   stem,_,p=f.name.partition('/')
   assert stem.endswith('-'+r['commit'])
   if not p.endswith('.py') or not f.isfile():continue
   assert p not in seen and not p.startswith('/') and '..' not in p.split('/')
   seen.add(p)
   if p in r['rank'][:10] and f.size<8000000 and not re.search(r'(?i)(?:^|/)(?:security|auth|csrf|advisories|test(?:s|ing)?|vendor|external)(?:/|[.\-_]|$)',p):
    nbytes+=f.size;assert nbytes<=200000000
    src[p]=bundle.extractfile(f).read().decode('utf8',errors='replace')
 return seen,src
def features(r,archive,pkt):
 p=json.load(gzip.open(pkt));assert p['iid']==r['iid'] and p['snapshot_id']==r['snapshot_id']
 q=words(json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'])
 paths,src=snapshot(r,archive)
 pool=list(dict.fromkeys(r['rank'][10:]+r['extra'])); assert not set(pool)&set(r['rank'][:10])
 table=defaultdict(set)
 for path in paths:
  bits=module(path).split('.')
  for ix in range(len(bits)-1):table['.'.join(bits[ix:])].add(path)
  table[module(path)].add(path)
 degree=Counter();votes=defaultdict(lambda:[set(),set(),set()]);lex=Counter()
 for path,code in src.items():
  def find(m):
   a=table.get(m,set())-{path}
   return next(iter(a)) if len(a)==1 else None
  pkg=module(path) if path.endswith('/__init__.py') else module(path).rpartition('.')[0]
  try:z=ast.parse(code)
  except (SyntaxError,ValueError,RecursionError):continue
  neighbors=set();aliases=defaultdict(set);sources=code.splitlines()
  for a in ast.walk(z):
   if not isinstance(a,(ast.ImportFrom,ast.Import)):continue
   m=None
   if isinstance(a,ast.ImportFrom):
    m=a.module or ''
    if a.level:
     try:m=resolve_name('.'*a.level+m,pkg)
     except ImportError:continue
    if orig:=find(m):neighbors.add(orig)
   for v in a.names:
    if v.name=='*':continue
    if m is None:
     op=find(v.name);key=v.asname or v.name.split('.')[0]
    else:
     op=find((m+'.' if m else '')+v.name) or find(m);key=v.asname or v.name
    if op:neighbors.add(op)
    if a in z.body:aliases[key].add(op)
    if op in pool:lex[op]+=len(q&words(v.name+' '+key+' '+op))
  degree.update(neighbors)
  for fn in ast.walk(z):
   if not isinstance(fn,(ast.AsyncFunctionDef,ast.FunctionDef)):continue
   local=set();uses=[];stack=list(fn.body)
   local.update(a.arg for a in ast.walk(fn.args) if isinstance(a,ast.arg))
   while stack:
    v=stack.pop()
    if isinstance(v,(ast.ClassDef,ast.AsyncFunctionDef,ast.FunctionDef,ast.Lambda)):continue
    if isinstance(v,ast.Name):
     if isinstance(v.ctx,ast.Store):local.add(v.id)
     elif isinstance(v.ctx,ast.Load) and v.id in aliases:uses.append((v.id,v.lineno))
    elif isinstance(v,ast.alias):local.add(v.asname or v.name.split('.')[0])
    stack.extend(ast.iter_child_nodes(v))
   matched=bool(q & words(fn.name+' '+' '.join(a.arg for a in ast.walk(fn.args) if isinstance(a,ast.arg))))
   ident=path,fn.lineno
   for k,ln in uses:
    linked=matched or (ln<=len(sources) and bool(q & words(sources[ln-1])))
    for op in aliases[k]:
     if op not in pool:continue
     if linked:votes[op][2].add(ident)
     if len(aliases[k])==1 and k not in local:
      votes[op][1].add(ident)
      if linked:votes[op][0].add(ident)
 data={j:tuple(map(len,votes[f]))+(degree[f],lex[f]) for j,f in enumerate(pool) if degree[f] or f in r['extra']}
 orig=[pool.index(f) for f in r['extra']]
 return pool,orig,data
def choices(orig,X):
 assert len(orig)==len(set(orig))==5
 rank=dict(full=lambda x:(x[0],x[1]),no_query=lambda x:(x[1],),no_unique=lambda x:(x[2],),degree=lambda x:(x[3],),literal=lambda x:(x[4],),import_order=lambda x:(0,))
 a={'original':orig,'rank_11_15':list(range(5))}
 lists={k:sorted(X,key=lambda j:(score(X[j]),-j),reverse=True) for k,score in rank.items()}
 for k,u in lists.items():a[k]=u[:5]
 if not any(x[0] for x in X.values()):a['full']=orig
 n=len(set(a['full'])-set(orig))
 for k,u in lists.items():
  b=[t for t in u if t in orig][:5-n]+[t for t in u if t not in orig][:n]
  assert len(b)==len(set(b))==5
  a[k+'_quota']=b
 assert set(a['full'])==set(a['full_quota'])
 return a
def predict(src,packets,poolpath,digests,out):
 split=read(poolpath);cases=read(P(src)/'cases.jl')
 assert len(cases)==263 and Counter(split[i]['split'] for i in cases)=={'discovery':177,'audit':86}
 hashes={}
 for p in sorted(P(digests).glob('doc-*.jl')):
  hashes.update({z['iid']:z['sha256'] for z in map(json.loads,p.open())})
 assert set(cases)==set(hashes)
 rows=[]
 for z,(i,raw) in enumerate(sorted(cases.items()),1):
  r={k:raw[k] for k in ('iid','commit','rank','extra','snapshot_id')}
  assert not split[i]['skip'] and r['rank']==split[i]['files']
  fn=P(src)/(i+'.tgz');q=P(packets)/(i+'.json.gz')
  assert hashes[i]==sha(fn.read_bytes())
  pool,orig,X=features(r,fn,q)
  a=choices(orig,X)
  rows.append(dict(iid=i,split=split[i]['split'],a=a,features=X,files=pool,entry=r['rank'][:10],packet=sha(q.read_bytes()),source=hashes[i]))
  if not z%50:print(z,flush=True)
 f=P(out);f.write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows))
 print('frozen SHA256',sha(f.read_bytes()))
if __name__=='__main__':predict(*sys.argv[1:])

