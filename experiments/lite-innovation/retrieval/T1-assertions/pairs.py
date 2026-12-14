"""Pre-fix static pairs. No imports from examined repositories."""
from bridge import *
import random
risk2=re.compile(r'(?i)(?:password|credential|login|csrf|exploit|access_token|private_key|authenticat|security|injection|vulnerab|attack|denial.of.service|malicious|cve[-_0-9]|xss|ssrf|sqlinject)')
@functools.lru_cache(maxsize=80000)
def tokenize(text):return set(terms(text))|set(re.findall(r'(?<!\w)-?\d{1,4}(?!\w)',text))
def api(n):
 a=[]
 while isinstance(n,ast.Attribute):
  a.append(n.attr);n=n.value
 if isinstance(n,ast.Name):a.append(n.id);return '.'.join(reversed(a))
 return ''
def claim(node):
 if isinstance(node,ast.Assert):
  c=node.test
  if isinstance(c,ast.Compare) and len(c.comparators)==1 and isinstance(c.ops[0],(ast.Eq,ast.Is,ast.NotEq,ast.IsNot)):
   if isinstance(c.left,ast.Call):return c.left,c.comparators[0],type(c.ops[0]).__name__
   if isinstance(c.comparators[0],ast.Call):return c.comparators[0],c.left,type(c.ops[0]).__name__
  if isinstance(c,ast.Call):return c,ast.Constant(True),'truth'
  if isinstance(c,ast.UnaryOp) and isinstance(c.op,ast.Not) and isinstance(c.operand,ast.Call):return c.operand,ast.Constant(False),'truth'
 if isinstance(node,ast.Call):
  q=api(node.func).split('.')[-1];a=node.args
  if q in ('assertEqual','assertEquals','assertAlmostEqual','assertIs','assertNotEqual','assertIsNot','assert_array_equal','assert_allclose','assert_equal','assert_almost_equal') and len(a)>=2:
   if isinstance(a[0],ast.Call):return a[0],a[1],q
   if isinstance(a[1],ast.Call):return a[1],a[0],q
  if q in ('assertTrue','assertFalse') and a and isinstance(a[0],ast.Call):return a[0],ast.Constant(q=='assertTrue'),'truth'
 return None
def imports(body):
 d={}
 for n in body:
  if isinstance(n,ast.ImportFrom) and n.module and not n.level:
   for a in n.names:
    if a.name!='*':d[a.asname or a.name]=n.module+'.'+a.name
  if isinstance(n,ast.Import):
   for a in n.names:d[a.asname or a.name.split('.')[0]]=a.name if a.asname else a.name.split('.')[0]
 return d
fn=(ast.FunctionDef,ast.AsyncFunctionDef)
def parse_tests(text):
 if not ('assert' in text):return []
 try:z=ast.parse(text)
 except (SyntaxError,ValueError,RecursionError):return []
 symbols=imports(z.body);out=[]
 def collect(test,cls):
  if not test.name.startswith('test') or risk2.search(test.name+' '+cls):return
  local=symbols|imports(test.body)
  for node in ast.walk(test):
   h=claim(node)
   if not h:continue
   call,e,op=h
   fun=api(call.func)
   root,sep,rest=fun.partition('.')
   if root not in local:continue
   name=local[root]+sep+rest
   operands=call.args+[k.value for k in call.keywords]
   if not operands or len(operands)>12:continue
   try:argv=tuple(ast.unparse(k)[:250] for k in operands);expect=ast.unparse(e)[:250]
   except (ValueError,RecursionError):continue
   if risk2.search(' '.join([name,expect,*argv])):continue
   layout=(len(call.args),tuple(k.arg or '**' for k in call.keywords))
   out.append(((cls,name,op,layout),argv,expect,tuple(sorted(tokenize(test.name+' '+name+' '+' '.join(argv)+' '+expect)))))
 for n in z.body:
  if isinstance(n,fn):collect(n,'')
  elif isinstance(n,ast.ClassDef):
   for k in n.body:
    if isinstance(k,fn):collect(k,n.name)
 return out
def parse(r,file):
 py={};tests=[];size=0
 with tarfile.open(file,'r:gz') as tar:
  for obj in tar:
   prefix,_,p=obj.name.partition('/')
   assert prefix.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not obj.isfile() or not p.endswith('.py') or obj.size>3000000 or risk2.search(p):continue
   *dirs,b=p.split('/');test=bool(set(dirs)&{'tests','testing','test'} or b.startswith('test_') or b.endswith('_test.py') or b=='test.py')
   if not test and deny.search(p):continue
   size+=obj.size;assert size<200000000
   data=tar.extractfile(obj).read();key=(test,hashlib.sha256(data).digest())
   if key not in cache:
    text=data.decode('utf8',errors='replace')
    cache[key]=parse_tests(text) if test else process_module(text)
   if test:
    if cache[key]:tests.append((p,cache[key]))
   else:py[p]=cache[key]
 return py,tests
def make(r,archive,packet):
 py,tests=parse(r,archive);lookup=index(py);FS=r['rank'];occ=[];considered=0
 for file,obs in tests:
  groups=defaultdict(list)
  for k,args,out,t in obs:
   considered+=1
   if not (h:=lookup('',k[1])):continue
   groups[k].append((args,out,t,h[2]))
  for k,g in groups.items():
   outcomes=[z[1] for z in g];shuffled=outcomes.copy();random.Random('assert-v1:'+file+':'+str(k)).shuffle(shuffled)
   pool=defaultdict(list)
   for j,(a,e,t,p) in enumerate(g):
    for slot in range(len(a)):pool[(slot,a[:slot]+a[slot+1:])].append(j)
   eligible=[set() for _ in g]
   for (slot,_),js in pool.items():
    if len(js)<2:continue
    for j in js:
     for l in js:
      if g[j][0][slot]==g[l][0][slot]:continue
      eligible[j].add(1)
      if outcomes[j]!=outcomes[l]:eligible[j].add(2)
      if shuffled[j]!=shuffled[l]:eligible[j].add(3)
     if len(eligible[j])==3:continue
   for j,(a,e,t,p) in enumerate(g):occ.append((p,t,{0}|eligible[j]))
 z=json.load(gzip.open(packet));assert z['iid']==r['iid'] and z['snapshot_id']==r['snapshot_id']
 issue=json.loads(z['terminal_prefix'].split('\n',1)[1])['issue'];q=tokenize(issue)
 freq=Counter(t for p,bag,c in occ for t in bag if t in q)
 weight={w:math.log((1+len(occ))/(.5+f)) for w,f in freq.items()}
 rows=sorted(((sum(weight.get(w,0) for w in bag)/math.sqrt(len(bag)+4),p,c) for p,bag,c in occ),key=lambda z:-z[0])
 def project(k):
  found=defaultdict(list);n=0
  for score,p,c in rows:
   if k not in c or score<=0:continue
   n+=1;found[p].append((score,n))
   if n==24:break
  return [[round(t,7) for t in ([1.,x[0][0]/5,1/math.sqrt(x[0][1]),math.log1p(len(x)),math.log1p(sum(v for v,j in x))/3] if x else [0.]*5)] for x in [found.get(p) for p in FS]]
 return dict(iid=r['iid'],considered=considered,grounded=len(occ),paired=sum(1 in c for p,t,c in occ),conditional=sum(2 in c for p,t,c in occ),x=[project(k) for k in range(4)])
def main(src,packets,n,k):
 cases=read(Path(src)/'cases.jl');out=Path('pair-'+str(k)+'.jl');done=read(out) if out.exists() else {}
 for j,(i,r) in enumerate(sorted(cases.items())):
  if j%int(n)!=int(k) or i in done:continue
  if len(cache)>27000:cache.clear()
  a=make(r,Path(src)/(i+'.tgz'),Path(packets)/(i+'.json.gz'))
  with out.open('a') as fp:fp.write(json.dumps(a,sort_keys=True,separators=(',',':'))+'\n')
  print(i,a['grounded'],a['paired'],a['conditional'],a['x'][1]!=a['x'][2],flush=True)
if __name__=='__main__':main(*sys.argv[1:])
