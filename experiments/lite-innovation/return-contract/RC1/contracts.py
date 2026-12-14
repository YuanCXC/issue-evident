"""RC1. No imports of subject modules. All expressions examined as ASTs only."""
import ast, re
from collections import Counter,defaultdict
from dataclasses import dataclass
FNS=ast.FunctionDef,ast.AsyncFunctionDef
BAD=re.compile(r'(?i)^(?:__|.*(?:authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious|exploit|encrypt|decrypt|hack|bypass))')
TOP=frozenset({('?',None)})
NONE=frozenset({('NoneType',None)})
BOOL=frozenset({('bool',None)})
BOTTOM=frozenset()
def val(t,n=None):return frozenset({(t,n)})
def stable(a):
 # Keep list kind, not length, once a mutable reference can escape.
 return frozenset((k,None if k=='list' else n) for k,n in a)
def collide(out,obs):
 # Disjoint iff every possible normal outcome contradicts observed kind/length.
 # A proved explicit raise with no normal result has no possible displayed value.
 kind,size=obs
 def incompatible(k,n):
  if k=='?':return False
  if kind in ('len','unpack'):
   if k in ('NoneType','int','float','complex','bool'):return True
   if k in ('tuple','list','str','bytes') and n is not None:return n!=size
   return False
  if kind!=k:return True
  return size is not None and n is not None and size!=n
 return all(incompatible(*t)for t in out)
def closed(a):return not any(k=='?'for k,_ in a)
def literal(x):
 if isinstance(x,ast.Constant):
  t=x.value
  if t is None:return NONE
  if type(t) in (str,bytes):return val(type(t).__name__,len(t))
  if type(t) in (bool,int,float,complex):return val(type(t).__name__)
 if isinstance(x,(ast.Tuple,ast.List)):
  return val('tuple'if isinstance(x,ast.Tuple)else'list',None if any(isinstance(y,ast.Starred)for y in x.elts)else len(x.elts))
 if isinstance(x,(ast.Dict,ast.DictComp)):return val('dict')
 if isinstance(x,(ast.Set,ast.SetComp)):return val('set')
 if isinstance(x,ast.ListComp):return val('list')
 if isinstance(x,ast.UnaryOp):
  if isinstance(x.op,ast.Not):return BOOL
  if isinstance(x.op,(ast.UAdd,ast.USub))and isinstance(x.operand,ast.Constant)and type(x.operand.value)in(int,float,complex):return val(type(x.operand.value).__name__)
 if isinstance(x,ast.Compare) and all(isinstance(q,(ast.Is,ast.IsNot,ast.In,ast.NotIn))for q in x.ops):return BOOL
def syntactic(f):
 if not isinstance(f,ast.FunctionDef)or f.decorator_list:return TOP
 def visit(x):
  if isinstance(x,(*FNS,ast.Lambda,ast.ClassDef)):return
  yield x
  for y in ast.iter_child_nodes(x):yield from visit(y)
 def domain(x):
  if x is None:return NONE
  if isinstance(x,ast.IfExp):return domain(x.body)|domain(x.orelse)
  return literal(x)or TOP
 out=BOTTOM
 for stmt in f.body:
  for n in visit(stmt):
   if isinstance(n,(ast.Yield,ast.YieldFrom)):return TOP
   if isinstance(n,ast.Return):out|=domain(n.value)
 if not isinstance(f.body[-1],(ast.Return,ast.Raise)):out|=NONE
 return out or TOP
def bindings(n):
 if isinstance(n,(ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef)):yield n.name
 elif isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)):yield n.id
 elif isinstance(n,(ast.Global,ast.Nonlocal)):yield from n.names
 elif isinstance(n,ast.alias):yield n.asname or n.name.split('.')[0]
 elif isinstance(n,(ast.arg,ast.ExceptHandler,ast.MatchStar,ast.MatchAs)):
  s=getattr(n,'arg',None)or getattr(n,'name',None)
  if s:yield s
 elif isinstance(n,ast.MatchMapping)and n.rest:yield n.rest
def module_scope(node):
 yield node
 if isinstance(node,(*FNS,ast.ClassDef,ast.Lambda)):return
 for ch in ast.iter_child_nodes(node):yield from module_scope(ch)
def calls(node):
 return {n.func.id for stmt in node.body for n in ast.walk(stmt) if isinstance(n,ast.Call)and isinstance(n.func,ast.Name)and not BAD.match(n.func.id)}
class Module:
 def __init__(self,root):
  pool=defaultdict(list);self.map=defaultdict(list)
  for f in root.body:
   if isinstance(f,ast.FunctionDef)and not BAD.match(f.name):pool[f.name].append(f)
  bind=Counter(t for n in module_scope(root)for t in bindings(n))
  glob=set();dynamic=False
  for x in ast.walk(root):
   if isinstance(x,ast.Global):glob.update(x.names)
   if isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id in ('globals','exec','eval','vars'):dynamic=True
  self.raw=pool;self.top={}
  if not dynamic and not bind['*']:
   self.top={a:b[0]for a,b in pool.items()if len(b)==1 and bind[a]==1 and a not in glob and not b[0].decorator_list}
  self.locals={};self.reach={}
 def upper(self,f):
  # Optimistic: any nested direct name in the body, regardless of return flow, local shadowing or control.
  def hits(n):
   if n not in self.reach:self.reach[n]=calls(n)&self.raw.keys()
   return self.reach[n]
  a=hits(f)
  return int(bool(a))+int(any(hits(n)for t in a for n in self.raw[t]))
 def blocked(self,f):
  if f not in self.locals:
   det=set();bad=''
   for node in ast.walk(f):
    if node is not f:det.update(bindings(node))
    if isinstance(node,(ast.Yield,ast.YieldFrom,ast.Await,ast.Global,ast.Nonlocal,ast.NamedExpr)):bad='special'
   if not isinstance(f,ast.FunctionDef)or f.decorator_list:bad='wrapped'
   self.locals[f]=(det,bad)
  return self.locals[f]
class Analyzer:
 def __init__(self,m):
  self.m=m;self.calls=0;self.nodes=0;self.used=set();self.fail=Counter()
 def unk(self,s):
  self.fail[s]+=1;return TOP
 def calc(self,f,d=3,stack=()):
  if f in stack:return self.unk('cycle')
  if self.calls>=32:return self.unk('cap')
  self.calls+=1;self.used.add(f)
  blocked,why=self.m.blocked(f)
  if why:return self.unk(why)
  def expr(x,env):
   if x is None:return NONE
   self.nodes+=1
   if self.nodes>1024:return self.unk('cap')
   t=literal(x)
   if t is not None:return t
   if isinstance(x,ast.IfExp):return expr(x.body,env)|expr(x.orelse,env)
   if isinstance(x,ast.Name):
    if x.id in env:return env[x.id]
    return self.unk('name')
   if isinstance(x,ast.Call):
    if not isinstance(x.func,ast.Name):return self.unk('dynamic')
    if x.func.id in blocked or x.func.id not in self.m.top:return self.unk('unbound')
    if any(isinstance(t,ast.Starred)for t in x.args)or any(t.arg is None for t in x.keywords):return self.unk('spread')
    if not d:return self.unk('depth')
    # Summarize for all possible arguments, not a guessed binding to a reported value.
    return self.calc(self.m.top[x.func.id],d-1,stack+(f,))
   return self.unk('expr')
  def block(stmts,env):
   got=BOTTOM
   for s in stmts:
    self.nodes+=1
    if self.nodes>1024:return self.unk('cap'),None
    if isinstance(s,ast.Return):return got|expr(s.value,env),None
    if isinstance(s,ast.Raise):return got,None
    if isinstance(s,(ast.Pass,ast.Expr,ast.Assert)):continue
    if isinstance(s,(ast.Assign,ast.AnnAssign)):
     targets=[s.target]if isinstance(s,ast.AnnAssign)else s.targets
     if s.value is None:continue
     if len(targets)!=1 or not isinstance(targets[0],ast.Name):return self.unk('target'),None
     out=expr(s.value,env)
     if not out:return got,None
     env[targets[0].id]=stable(out);continue
    if isinstance(s,ast.If):
     a,x=block(s.body,env.copy());b,y=block(s.orelse,env.copy())
     got|=a|b
     if x is None and y is None:return got,None
     if x is None:env=y
     elif y is None:env=x
     else:env={k:x.get(k,TOP)|y.get(k,TOP)for k in x.keys()|y.keys()}
     continue
    return self.unk('flow'),None
   return got,env
  ret,end=block(f.body,{})
  if end is not None:ret|=NONE
  return ret
def analyze(m,f):
 bags=[syntactic(f)];uses=[];reason=[];nodes=[]
 for d in (0,1,3):
  z=Analyzer(m)
  try:v=z.calc(f,d)
  except RecursionError:v=z.unk('cap')
  bags.append(v);uses.append(len(z.used));nodes.append(z.nodes);reason.append(sorted(z.fail))
 return dict(upper=m.upper(f),domains=[sorted([list(e)for e in v],key=str)for v in bags],defs=uses,nodes=nodes,block=reason)

