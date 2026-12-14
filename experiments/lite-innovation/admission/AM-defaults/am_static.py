"""Pre-fix syntax only: no execution/import/eval of project or issue snippets."""
from static_source import *
import textwrap
def chunks(s):
 fence=None;block=[];loose=[];m_rank=None
 for line in s.splitlines()+['']:
  f=re.match(r'^\s*(\x60{3,}|~{3,})\s*([^ \t]*)\s*$',line)
  if fence:
   if f and f[1]==fence and not f[2]:
    if lang in ('','python','py','python3','pycon'):yield block
    block=[];fence=None
   else:block.append(line)
   continue
  kind='prompt' if re.match(r'^\s*(?:>>>|\.\.\.)\s',line) else 'indent' if line.strip() and line.startswith(('    ','\t')) else None
  if f or kind!=m_rank or kind is None:
   if loose:yield loose
   loose=[];m_rank=None
  if f:fence=f[1];lang=f[2].lower()
  elif kind:m_rank=kind;loose.append(line)
def passages(s):
 for b in chunks(s):
  if any(re.match(r'^\s*>>>\s',x) for x in b):
   group=[]
   for x in b+['']:
    m=re.match(r'^\s*(>>>|\.\.\.)\s(.*)$',x)
    if m and (m[1]=='>>>' or group):group.append(m[2])
    elif group:yield '\n'.join(group);group=[]
  else:yield textwrap.dedent('\n'.join(b))
def access(node):
 if isinstance(node,ast.Name):return (node.id,)
 if isinstance(node,ast.Attribute):
  root=access(node.value)
  if root:return (*root,node.attr)
 return ()
def form(call,env):
 z=access(call.func)
 if not z or any(isinstance(k,ast.Starred) for k in call.args):return
 if any(y.arg is None for y in call.keywords):return
 kw=tuple(sorted(y.arg for y in call.keywords))
 if len(set(kw))!=len(kw):return
 if any(isinstance(a,(ast.Starred,ast.NamedExpr,ast.Await,ast.YieldFrom,ast.Yield,ast.Lambda,ast.GeneratorExp,ast.ListComp,ast.DictComp,ast.SetComp)) or (isinstance(a,ast.Constant) and a.value is Ellipsis) for a in ast.walk(call)):return
 path=env.get(z[0]);q=(*path,*z[1:]) if path else ()
 return (z[-1],q,len(call.args),kw)
def calls(s):
 found=set()
 for text in passages(s):
  try:body=ast.parse(text).body
  except (ValueError,SyntaxError,RecursionError):continue
  env={}
  for st in body:
   if isinstance(st,(ast.Import,ast.ImportFrom)):
    if isinstance(st,ast.ImportFrom) and (st.level or not st.module):break
    if any(a.name=='*' for a in st.names):break
    for alias in st.names:
     z=alias.name.split('.')
     if isinstance(st,ast.ImportFrom):name=alias.asname or alias.name;spec=(*st.module.split('.'),alias.name)
     else:name=alias.asname or z[0];spec=tuple(z if alias.asname else z[:1])
     env[name]=spec if name not in env else None
    continue
   k=None
   if isinstance(st,ast.Assign) and len(st.targets)==1 and isinstance(st.targets[0],ast.Name):k=st.targets[0].id;v=st.value
   elif isinstance(st,ast.Expr):v=st.value
   elif isinstance(st,ast.Assert):v=st.test
   else:break
   if any(isinstance(a,(ast.NamedExpr,ast.Await,ast.YieldFrom,ast.Yield)) for a in ast.walk(v)):break
   if isinstance(v,ast.Call):
    for c in [v,*v.args,*[q.value for q in v.keywords]]:
     if isinstance(c,ast.Call) and (h:=form(c,env)):found.add(h)
   if k:env[k]=None
 return sorted(found)
def declared(body):
 """Recognized static names only; reject conditional rebinding and wildcard imports."""
 z=Counter()
 def visit(n):
  if isinstance(n,(*F,ast.ClassDef)):z[n.name]+=1;return
  if isinstance(n,ast.Lambda):return
  if isinstance(n,ast.alias):
   z[n.asname or n.name.split('.')[0]]+=1;return
  if isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)):z[n.id]+=1
  if isinstance(n,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar)) and n.name:z[n.name]+=1
  for child in ast.iter_child_nodes(n):visit(child)
 for st in body:visit(st)
 return z
def actual_definitions(tree):
 names=declared(tree.body);db={}
 if names['*']:return db
 def basic(fn):
  return isinstance(fn,ast.FunctionDef) and not fn.decorator_list and not getattr(fn,'type_params',()) and not any(isinstance(x,(ast.Yield,ast.YieldFrom,ast.Await)) for x in ast.walk(fn))
 for st in tree.body:
  if not isinstance(st,(ast.ClassDef,ast.FunctionDef)) or names[st.name]!=1:continue
  if basic(st):db[st.name]=(st,False)
  if not isinstance(st,ast.ClassDef) or st.decorator_list or st.keywords or getattr(st,'type_params',()):continue
  if st.bases and not (len(st.bases)==1 and isinstance(st.bases[0],ast.Name) and st.bases[0].id=='object' and not names['object']):continue
  z=declared(st.body)
  if z['__new__'] or z['__init__']!=1 or z['*']:continue
  for fn in st.body:
   if basic(fn) and fn.name=='__init__':db[st.name+'.__init__']=(fn,True)
 return db
def literal(v):return isinstance(v,ast.Constant) and (v.value is None or type(v.value) is bool)
def omitted(fn,constructor,n,kw):
 a=fn.args;pos=[b.arg for b in [*a.posonlyargs,*a.args]];ko=[b.arg for b in a.kwonlyargs]
 if len(set(pos+ko))!=len(pos+ko) or len(kw)!=len(set(kw)):return
 if constructor:
  if not pos or pos[0]!='self':return
  n+=1
 if n>len(pos):return
 given=set(pos[:n]);allowed=set(pos[len(a.posonlyargs):]+ko)
 if given.intersection(kw) or not set(kw)<=allowed:return
 given.update(kw)
 defaults=[None]*(len(pos)-len(a.defaults))+a.defaults+a.kw_defaults;out={}
 for name,d in zip(pos+ko,defaults):
  if name in given:continue
  if d is None:return
  if literal(d):out[name]=d.value
 return out
def branch(fn,missing):
 b=fn.body
 if b and isinstance(b[0],ast.Expr) and isinstance(b[0].value,ast.Constant) and isinstance(b[0].value.value,str):b=b[1:]
 if not b or not isinstance(b[0],ast.If):return
 g=b[0];test=g.test
 if isinstance(test,ast.Name):name=test.id;truth=lambda a:bool(a)
 elif isinstance(test,ast.UnaryOp) and isinstance(test.op,ast.Not) and isinstance(test.operand,ast.Name):name=test.operand.id;truth=lambda a:not a
 elif isinstance(test,ast.Compare) and len(test.ops)==1 and isinstance(test.ops[0],(ast.Is,ast.IsNot)) and isinstance(test.left,ast.Name) and literal(test.comparators[0]):
  name=test.left.id;wanted=test.comparators[0].value
  truth=lambda a:(a is wanted) if isinstance(test.ops[0],ast.Is) else (a is not wanted)
 else:return
 if name not in missing:return
 other=g.orelse or b[1:]
 arms=None
 if g.body and other and all(isinstance(v,(ast.Return,ast.Raise)) for v in (g.body[0],other[0])):arms=(other[0],g.body[0])
 return name,missing[name],truth,arms
def terms(n):
 out=set()
 for x in ast.walk(n):
  if isinstance(x,ast.Name):out.update(words(x.id))
  elif isinstance(x,ast.Attribute):out.update(words(x.attr))
  elif isinstance(x,ast.Constant) and isinstance(x.value,str):out.update(words(x.value))
  elif isinstance(x,ast.keyword) and x.arg:out.update(words(x.arg))
 return out
def endpoint(g,vis,issue,excluded):
 name,value,truth,arms=g
 if not arms or any(not set(range(a.lineno,a.end_lineno+1))<=vis for a in arms):return
 a=terms(arms[0]);b=terms(arms[1]);cut=words(name)|excluded
 return tuple(len((issue-cut)&w) for w in (a-b,b-a))
