"""Read benign test definitions as bounded text, never import or call them."""
from source import *
BAD=re.compile(r'(?i)cve[-_ ]?\d|vulnerab|exploit|securit|inject|payload|xss|sqli|csrf|ssrf|smuggl|traversal|malici|passwd|password|authentic|authorization|access_token|secret_key|cryptogr|attack|malware|shellcode|bypass|privilege|denial.of.service|untrusted|dangerous|credentials?|private.key|login')
SKIP=re.compile(r'(?i)(?:^|/)(?:vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?|samples?|examples?|auth|secrets?)(?:/|[.\-_]|$)')
TESTFILE=re.compile(r'(^|/)(?:tests?/|testing/|test[^/]*\.py$|[^/]*_test\.py$)')
HEADER=re.compile(r'fixture|parametrize|parametrized|setUp|setup_method|setup_class|setup_function|setup_test|self\.|cls\.')
SETUP={'setUp','setUpClass','setUpTestData','setup_method','setup_class','setup_function','setup_test','setup'}
FUN=(ast.FunctionDef,ast.AsyncFunctionDef)
BLOCK=stop|set('self cls assert test pytest unittest setup data tests expected result return class fixture fixtures parametrize raises function create error testings true false default user get none'.split())
def terms(z):
 return set(w for w in re.findall(r'[a-z][a-z0-9]{2,}',re.sub(r'([a-z0-9])([A-Z])',r'\1 \2',z).lower()) if w not in BLOCK)
def callname(n):
 return n.id if isinstance(n,ast.Name) else n.attr if isinstance(n,ast.Attribute) else ''
def named(n):
 return callname(n.func) if isinstance(n,ast.Call) else callname(n)
def seq(n):return n.elts if isinstance(n,(ast.Tuple,ast.List)) else []
def txt(n):return n.value if isinstance(n,ast.Constant) and type(n.value) is str else ''
def eligible(u):return len(u)>=3 and u.lower() not in BLOCK and not u.startswith(('_','test_','assert')) and not BAD.search(u)
def walk(n):
 if isinstance(n,(ast.Assert,ast.Lambda,*FUN,ast.ClassDef)):return
 if isinstance(n,ast.Call) and named(n).lower().startswith(('assert','raises','fail','warns')):return
 yield n
 for m in ast.iter_child_nodes(n):yield from walk(m)
def symbols(n):
 return {callname(t) for t in walk(n) if isinstance(t,(ast.Attribute,ast.Name)) and isinstance(t.ctx,ast.Load) and eligible(callname(t))}
def namekey(n):
 if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id in ('self','cls'):return '.'+n.attr
 if isinstance(n,ast.Name):return n.id
 return ''
def assignment(n):
 if isinstance(n,(ast.Assign,ast.AnnAssign)) and n.value is not None:
  for t in (n.targets if isinstance(n,ast.Assign) else [n.target]):
   if (k:=namekey(t)):yield k,symbols(n.value)
def clip(n,lines):
 return '\n'.join(lines[n.lineno-1:n.end_lineno])
def env(body,cls,lines):
 out=defaultdict(set)
 for n in body:
  if isinstance(n,(ast.Assign,ast.AnnAssign)) and cls and not BAD.search(clip(n,lines)):
   for k,v in assignment(n):out['.'+k].update(v)
  if not isinstance(n,FUN) or BAD.search(n.name):continue
  f=next((d for d in n.decorator_list if named(d) in ('fixture','yield_fixture')),None)
  if n.name not in SETUP and not f:continue
  block=clip(n,lines)
  if len(block)>16000 or BAD.search(block):continue
  fn=n.name;known={}
  if f and isinstance(f,ast.Call):
   for t in f.keywords:
    if t.arg=='name' and txt(t.value):fn=txt(t.value)
   for t in f.keywords:
    if t.arg=='params':out[fn].update(symbols(t.value))
  for s in n.body:
   for k,v in assignment(s):
    known[k]=v
    if n.name in SETUP and k.startswith('.'):out[k].update(v)
   if f:
    for x in walk(s):
     if isinstance(x,(ast.Return,ast.Yield)) and x.value:
      out[fn].update(symbols(x.value));out[fn].update(known.get(namekey(x.value),()))
 return {u:v for u,v in out.items() if v}
def params(n):
 out=defaultdict(set)
 for d in n.decorator_list:
  if not (isinstance(d,ast.Call) and named(d)=='parametrize' and len(d.args)>=2):continue
  a=txt(d.args[0]);keys=[k.strip() for k in a.split(',')] if a else [txt(z) for z in seq(d.args[0])]
  for row in seq(d.args[1]):
   vals=row.args if isinstance(row,ast.Call) and named(row)=='param' else [row] if len(keys)==1 else seq(row)
   if len(keys)==len(vals):
    for k,v in zip(keys,vals):
     if k:out[k].update(symbols(v))
 return {k:v for k,v in out.items() if v}
def tests(raw):
 if 'def test' not in raw or not HEADER.search(raw):return []
 root=parse(raw)
 if not root:return []
 lines=raw.splitlines()
 gl=env(root.body,'',lines)
 out=[]
 for cls,body in [('',root.body)]+[(z.name,z.body) for z in root.body if isinstance(z,ast.ClassDef) and not BAD.search(z.name)]:
  local=gl|(env(body,cls,lines) if cls else {})
  for f in body:
   if not isinstance(f,FUN) or not f.name.startswith('test') or BAD.search(f.name) or f.end_lineno-f.lineno>350:continue
   if not local and not f.decorator_list:continue
   block=clip(f,lines)
   if len(block)>16000 or BAD.search(block):continue
   keys={a.arg for a in [*f.args.args,*f.args.kwonlyargs]}
   offers={k:v for k,v in (local|params(f)).items() if k.startswith('.') or k in keys}
   if not offers:continue
   used=set();direct=set()
   for stmt in f.body:
    for t in walk(stmt):
     if not isinstance(t,(ast.Name,ast.Attribute)) or not isinstance(t.ctx,ast.Load):continue
     k=namekey(t)
     if k in offers:used.add(k)
     elif eligible(callname(t)):direct.add(callname(t))
   u=sorted(offers);bound=set().union(*(offers[t] for t in used));allkeys=set().union(*offers.values())
   shuffled=set().union(*(offers[u[(j+1)%len(u)]] for j,t in enumerate(u) if t in used)) if len(u)>1 else set()
   vocabulary=terms(' '.join([cls,f.name,*sorted(direct|used)]))
   out.append((vocabulary,bound,allkeys,direct,shuffled))
 return out
def prod(s):
 root=parse(s)
 if not root:return set()
 return {n.name for n in ast.walk(root) if isinstance(n,(*FUN,ast.ClassDef)) and eligible(n.name)}
cache={}
def project(case,R,P):
 q=issue(case,P);Q=terms(q);F=case['rank'];K=set(F);cand=defaultdict(set);tf={};events=[];size=0
 a=R/'downstream'/(case['iid']+'.tgz')
 assert a.stat().st_size<=80000000 and sha(a.read_bytes())==case['archive']
 with tarfile.open(a,'r:gz') as tar:
  for f in tar:
   prefix,_,p=f.name.partition('/')
   assert prefix.endswith('-'+case['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not f.isfile() or f.size>3000000 or not p.endswith('.py') or SKIP.search(p) or BAD.search(p):continue
   test=bool(TESTFILE.search(p))
   if not test and (p not in K or exclude(p)):continue
   size+=f.size;assert size<=200000000
   b=tar.extractfile(f).read();k=(test,hashlib.sha256(b).digest())
   if k not in cache:
    if len(cache)>12000:cache.clear()
    s=b.decode('utf8',errors='replace')
    cache[k]=tests(s) if test else (prod(s),Counter(lex(s)))
   if test:events.extend(cache[k])
   else:
    syms,tf[p]=cache[k]
    for sym in syms:cand[sym].add(F.index(p))
 n=len(events);df=Counter(t for z,*_ in events for t in z&Q)
 def score(z):return round(sum(math.log((n+1)/(df[t]+.5)) for t in sorted(z&Q))/math.sqrt(len(z)+5),7) if len(z&Q)>=2 else 0.
 top=sorted(((score(z),j) for j,(z,*_) in enumerate(events) if len(z&Q)>=2),key=lambda a:(-a[0],a[1]))[:24]
 vote={k:[0.]*len(F) for k in ('full','direct','plain','uniform','union','shift')}
 for w,j in top:
  z,bound,general,direct,shuffled=events[j]
  for k,v in zip(vote,[bound,general,direct,bound,general|direct,shuffled]):
   for tok in sorted(v):
    for i in cand.get(tok,()):vote[k][i]+=(1 if k=='uniform' else w)/len(cand[tok])
 vote['bm25']=bm(q,[tf.get(p,Counter()) for p in F])
 return dict(n=len(F),files=len(tf),events=n,matched=len(top),active=any(vote['full']),vote={k:[round(z,7) for z in v] for k,v in vote.items()})
if __name__=='__main__':
 R,P=map(Path,sys.argv[1:3]);phase=sys.argv[3];m,j=map(int,sys.argv[4:6]);out={}
 for k,r in enumerate(data(R,phase)):
  if k%m!=j:continue
  out[r['iid']]=project(r,R,P)
  if len(out)%15==0:print(j,len(out),sum(z['active'] for z in out.values()),flush=True)
 write(f'fixture-{phase}-{j}.local',out)
