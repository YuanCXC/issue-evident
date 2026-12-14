"""Static scope and protocol index. No untrusted code execution."""
import ast,collections,functools,gzip,hashlib,json,math,re,sys,tarfile,warnings,textwrap
from pathlib import Path
from collections import Counter,defaultdict
warnings.filterwarnings('ignore',category=SyntaxWarning)
def load(p):return {r['iid']:r for r in map(json.loads,open(p))}
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
def reject(p):
 b=p.rsplit('/',1)[-1];return deny.search(p) or b.startswith(('test_','conftest')) or b.endswith('_test.py')
tok=re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
stop=set('self cls args kwargs all the use any str int bool function return true false from and raise none def this class flow guard handoff call result error file line code with python import list dict type for try pass object name'.split())
def words(a):return [w.lower() for w in tok.findall(a) if 3<=len(w)<=80 and w.lower() not in stop]
def value(x):
 if isinstance(x,ast.Name):return x.id
 if isinstance(x,ast.Attribute):return x.attr
 if isinstance(x,ast.keyword):return x.arg or ''
 if isinstance(x,ast.arg):return x.arg
 if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef)):return x.name
 return ''
def names(e):return {value(t).lower() for t in ast.walk(e) if value(t)}
def function(f):
 whole=set();guard=set();passed=set();defined=set();read=set()
 for n in ast.walk(f):
  a=value(n).lower()
  if a:
   whole.add(a)
   if isinstance(n,ast.arg) or isinstance(getattr(n,'ctx',None),ast.Store):defined.add(a)
   if isinstance(getattr(n,'ctx',None),ast.Load):read.add(a)
  if isinstance(n,(ast.If,ast.IfExp,ast.Assert,ast.While)):guard.update(names(n.test))
  elif isinstance(n,ast.Call):
   for e in n.args+n.keywords:passed.update(names(e))
 return whole,{'guard':guard,'flow':defined&read,'handoff':passed}
def index(text):
 tf=Counter(words(text));fun=[];defs=defaultdict(set)
 try:root=ast.parse(text)
 except (RecursionError,SyntaxError,ValueError):return tf,fun,defs
 for x in ast.walk(root):
  if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef)):fun.append(function(x))
  if isinstance(x,ast.ClassDef):
   defs[x.name].update(u.name for u in x.body if isinstance(u,(ast.FunctionDef,ast.AsyncFunctionDef)) and u.name.startswith('__'))
 return tf,fun,defs
cache={}
def archive(r,target):
 data={};n=0
 with tarfile.open(target,'r:gz') as z:
  for obj in z:
   top,_,p=obj.name.partition('/');assert top.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not obj.isfile() or obj.size>3000000 or not p.endswith('.py') or reject(p):continue
   n+=obj.size;assert n<180000000
   b=z.extractfile(obj).read();h=hashlib.sha256(b).digest()
   if h not in cache:cache[h]=index(b.decode('utf8',errors='replace'))
   data[p]=cache[h]
 return data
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
OPS={'Add':'add','Sub':'sub','Mult':'mul','MatMult':'matmul','Div':'truediv','FloorDiv':'floordiv','Mod':'mod','Pow':'pow','BitOr':'or','BitAnd':'and','BitXor':'xor','Eq':'eq','NotEq':'ne','Lt':'lt','Gt':'gt','LtE':'le','GtE':'ge','USub':'neg','UAdd':'pos','Invert':'invert'}
builtins={'len':'len','str':'str','repr':'repr','hash':'hash','bool':'bool','round':'round','abs':'abs','int':'int','float':'float','iter':'iter','next':'next','list':'iter','tuple':'iter','sorted':'iter','print':'str'}
def example(q):
 direct=set();classes=set();ops=set()
 for txt in blocks(q):
  try:root=ast.parse(txt)
  except (SyntaxError,ValueError,RecursionError):continue
  bindings={}
  def cls(n):
   if isinstance(n,ast.Name):return bindings.get(n.id)
   if isinstance(n,ast.Call):
    ident=value(n.func)
    if ident and ident[0].isupper():return ident
   return None
  def use(e,method):
   if not method:return
   d='__'+method+'__';ops.add(d);k=cls(e)
   if k:direct.add((k,d))
  for stmt in root.body:
   for n in ast.walk(stmt):
    if isinstance(n,ast.Call):
     if k:=cls(n):classes.add(k)
     if n.args:use(n.args[0],builtins.get(value(n.func)))
    elif isinstance(n,ast.Subscript):use(n.value,'setitem' if isinstance(n.ctx,ast.Store) else 'getitem')
    elif isinstance(n,ast.Compare):
     for op,rhs in zip(n.ops,n.comparators):
      if isinstance(op,(ast.In,ast.NotIn)):use(rhs,'contains')
      else:use(n.left,OPS.get(type(op).__name__))
    elif isinstance(n,ast.BinOp):use(n.left,OPS.get(type(n.op).__name__))
    elif isinstance(n,ast.UnaryOp):use(n.operand,OPS.get(type(n.op).__name__))
    elif isinstance(n,(ast.For,ast.comprehension)):use(n.iter,'iter')
   if isinstance(stmt,ast.Assign):
    for target in stmt.targets:
     if isinstance(target,ast.Name):bindings[target.id]=cls(stmt.value)
 return direct,classes,ops
def queries(P,E):
 notes=[]
 assert len(P['checks'])==len(E['evidence']['new_evidence'])
 for c,v in zip(P['checks'],E['evidence']['new_evidence']):
  if c['anchored'] or v['confirmed']:continue
  u=set(words(c['subject']));a=(set(words(c['when']))|set(words(c['effect'])))-u
  if u and a:notes.append((u,a,c['relation']))
 return notes
def build(r,base,packets,P,E):
 i=r['iid'];pkt=json.load(gzip.open(packets/(i+'.json.gz')));assert pkt['iid']==i and pkt['snapshot_id']==r['snapshot_id']
 q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue'];Q=set(words(q));P3=queries(P,E);direct,classes,ops=example(q)
 src=archive(r,base/(i+'.tgz'))
 average=sum(max(1,sum(c.values())) for c,_,_ in src.values())/len(src)
 df=Counter(w for c,_,_ in src.values() for w in Q&c.keys());idf={w:math.log(1+(len(src)-ct+.5)/(ct+.5)) for w,ct in df.items()}
 bm={};V={m:[Counter(),Counter(),Counter()] for m in ('M3','M4')}
 old=r['rank'][:10]+r['extra'];pos={p:j for j,p in enumerate(r['rank'])}
 for p,(terms,fn,defs) in src.items():
  if p in old:continue
  k=1.2*(.25+.75*max(1,sum(terms.values()))/average)
  bm[p]=sum(idf[w]*terms[w]*2.2/(terms[w]+k) for w in sorted(Q&terms.keys()))
  for subject,action,rel in P3:
   if not (subject&terms.keys() and action&terms.keys()):continue
   V['M3'][2][p]+=1
   same=typed=False
   for scope,role in fn:
    if subject&scope and action&scope:
     same=True
     if subject&role.get(rel,set()):typed=True;break
   V['M3'][0][p]+=int(typed);V['M3'][1][p]+=int(same)
  for c,d in defs.items():
   active=d&ops
   if not active:continue
   V['M4'][0][p]+=sum((c,t) in direct for t in active)
   V['M4'][1][p]+=len(active)*int(c in classes)
   V['M4'][2][p]+=len(active)
 normal=sorted(bm,key=lambda p:(-bm[p],pos.get(p,99999),p))
 original=sorted(normal,key=lambda p:pos.get(p,99999))
 def decide(m):
  values=V[m];n=int(any(v>0 for v in values[0].values()))
  choices={a:sorted(normal,key=lambda p:-counts[p])[:n] for a,counts in zip(('full','minus','alt'),values)}
  choices.update({'bm25':normal[:n],'rank':original[:n]})
  return dict(n=n,arms=choices)
 return dict(iid=i,npy=len(src),scope=len(P3),receivers=len(direct),M3=decide('M3'),M4=decide('M4'))
def main(base,packets,plan,execute,n,j):
 def checked(p,sha):
  b=p.read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==sha
  return load(p)
 P=checked(plan,'183191648c6b0c91a1767c533bac1eecf51ca07d');E=checked(execute,'868879c47e439f49be842f94ff9ef5d317936a40')
 cases=load(base/'cases.jl');assert len(cases)==263
 out=Path(f'stage-{j}.jl');done=load(out) if out.exists() else {}
 for a,i in enumerate(sorted(cases)):
  if a%n!=j or i in done:continue
  if len(cache)>4000:cache.clear()
  r={k:cases[i][k] for k in ('iid','rank','extra','commit','snapshot_id')}
  row=build(r,base,packets,P[i],E[i])
  with out.open('a') as f:f.write(json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')
  print(i,row['M3']['n'],row['M4']['n'],flush=True)
if __name__=='__main__':main(*map(Path,sys.argv[1:5]),*map(int,sys.argv[5:]))
