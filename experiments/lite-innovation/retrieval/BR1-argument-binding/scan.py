"""BR1 offline argument transport. Uses Python's inert syntax tree, never imports project modules."""
from __future__ import annotations
from pathlib import Path
import ast,builtins,math,keyword,warnings,re,sys,concurrent.futures,hashlib
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parent))
from inputs import cases,tree,lineok,GUARD,BAD,HIDE,js
warnings.filterwarnings('ignore',category=SyntaxWarning)
FUN=(ast.FunctionDef,ast.AsyncFunctionDef)
SCOPES=(*FUN,ast.ClassDef,ast.Lambda,ast.ListComp,ast.DictComp,ast.SetComp,ast.GeneratorExp)
STOP=set(keyword.kwlist)|set('the and that this now more than before not you are for our then new was have should had such same after like would will does but with out can from contains all into most let here use get set got find occurs may code import print def class true false raise self none return pass try while except elif else when which has isinstance any method type name index value values other example only object python line example data one file'.split())
IDENT=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]{2,80}')
def lex(s):return (x for x in IDENT.findall(s.lower()) if x not in STOP)
def bm25(txt,tf):
 q=set(lex(txt));n=len(tf);df=Counter(w for t in tf for w in q&t.keys())
 lens=[sum(t.values())for t in tf];avg=sum(lens)/n or 1
 return [round(sum(math.log((n+1)/(.5+df[w]))*2.2*t[w]/(t[w]+1.2*(.25+.75*L/avg))for w in sorted(q&t.keys())),7)for t,L in zip(tf,lens)]
def good(s):return bool(s)and not BAD.match(s)and not HIDE.search(s)and not GUARD.search(s)
def callshape(c):
 if any(isinstance(x,ast.Starred)for x in c.args)or any(not k.arg or not good(k.arg)for k in c.keywords):return
 name=c.func.id if isinstance(c.func,ast.Name)else c.func.attr if isinstance(c.func,ast.Attribute)else ''
 keys=tuple(sorted(k.arg for k in c.keywords))
 if not good(name) or len(set(keys))!=len(keys):return
 return name,isinstance(c.func,ast.Attribute),len(c.args),keys
def slots(q):return [*range(q[2]),*q[3]]
def shapes(text):
 z=set()
 for v in text.splitlines():
  v=re.sub(r'^(?:>>>|In\s*\[\d+\]\s*:)\s*','',v.strip(' \t\r\n\x60'))
  if len(v)>550 or '('not in v or not v.isprintable()or not lineok(v)or re.search(r'__\w+__|;|\\|\b(?:import|with|raise|globals|locals|getattr|setattr|input)\b',v):continue
  try:x=ast.parse(v)
  except (RecursionError,ValueError,SyntaxError,OverflowError):continue
  if len(x.body)!=1 or not isinstance(x.body[0],(ast.Assign,ast.AnnAssign,ast.Expr,ast.Assert))or sum(1 for _ in ast.walk(x))>160:continue
  for c in ast.walk(x):
   if not isinstance(c,ast.Call):continue
   q=callshape(c)
   if q and slots(q) and(q[1]or q[0]not in vars(builtins)):z.add(q)
 return sorted(z)
def signature(f,member=False):
 pos=f.args.posonlyargs+f.args.args;ka=f.args.kwonlyargs
 names=[x.arg for x in pos];k=[x.arg for x in ka]
 posonly={x.arg for x in f.args.posonlyargs}
 need=set(names[:len(pos)-len(f.args.defaults)])|{x for x,d in zip(k,f.args.kw_defaults)if d is None}
 has_self=False
 if f.decorator_list:
  if not member or len(f.decorator_list)!=1 or not isinstance(f.decorator_list[0],ast.Name)or f.decorator_list[0].id not in ('classmethod','staticmethod'):return
  has_self=f.decorator_list[0].id=='classmethod'
 elif member:has_self=True
 if has_self:
  if not names or names[0]not in ('self','cls'):return
  need.discard(names[0]);names=names[1:]
 return names,k,posonly,need,member
def bind(sig,q):
 if not sig or not q:return
 names,kw,posonly,need,member=sig
 if member and not q[1] or q[2]>len(names):return
 b=dict(enumerate(names[:q[2]]))
 for x in q[3]:
  if x in posonly or x in b.values()or x not in names+kw:return
  b[x]=x
 if not need<=set(b.values()):return
 return b
def nodes(body):
 stack=list(reversed(body))
 while stack:
  x=stack.pop();yield x
  if not isinstance(x,SCOPES):stack.extend(reversed(list(ast.iter_child_nodes(x))))
def bound(nodes):
 names=Counter()
 for n in nodes:
  if isinstance(n,(*FUN,ast.ClassDef)):names[n.name]+=1
  if isinstance(n,ast.Name)and isinstance(n.ctx,(ast.Store,ast.Del)):names[n.id]+=1
  if isinstance(n,(ast.Global,ast.Nonlocal)):names.update(n.names)
  if isinstance(n,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar))and n.name:names[n.name]+=1
  if isinstance(n,ast.MatchMapping)and n.rest:names[n.rest]+=1
  if isinstance(n,(ast.Import,ast.ImportFrom)):
   for a in n.names:names[a.asname or a.name.split('.')[0]]+=1
 return names
def consumption(ns,live):
 out=set()
 for n in ns:
  if isinstance(n,(ast.BinOp,ast.UnaryOp,ast.BoolOp,ast.Compare,ast.Attribute,ast.Subscript)):pieces=ast.iter_child_nodes(n)
  elif isinstance(n,(ast.If,ast.IfExp,ast.While,ast.Assert)):pieces=[n.test]
  else:continue
  for p in pieces:
   if isinstance(p,ast.Name)and isinstance(p.ctx,ast.Load)and p.id in live:out.add(p.id)
 return out
def modname(path):
 p=path[:-3].split('/')
 if p[0]=='src':p=p[1:]
 if p and p[-1]=='__init__':p=p[:-1]
 return tuple(p)
def absolute(path,node):
 if not node.level:return tuple((node.module or '').split('.'))if node.module else ()
 pkg=modname(path)
 if not path.endswith('/__init__.py'):pkg=pkg[:-1]
 if node.level>len(pkg):return ()
 return pkg[:len(pkg)-node.level+1]+(tuple(node.module.split('.'))if node.module else ())
def imports(path,m,globalnames):
 out={}
 if '*'in globalnames:return out
 for s in m.body:
  if not isinstance(s,(ast.Import,ast.ImportFrom)):continue
  for a in s.names:
   nm=a.asname or a.name.split('.')[0]
   if globalnames[nm]!=1 or not good(nm)or not good(a.name):continue
   if isinstance(s,ast.ImportFrom):
    p=absolute(path,s)
    if not p or not all(map(good,p)):continue
    out[nm]=(p+(a.name,),(),p)
   else:
    full=tuple(a.name.split('.'))
    if not all(map(good,full)):continue
    out[nm]=(full,()if a.asname else full[1:],full)
 return out
def resolve(c,imp,local):
 chain=[];f=c.func
 while isinstance(f,ast.Attribute):chain.append(f.attr);f=f.value
 if not isinstance(f,ast.Name)or f.id in local or f.id not in imp:return
 seq=tuple(reversed(chain));m,required,_=imp[f.id]
 if seq[:len(required)]!=required:return
 p=m+seq[len(required):]
 if len(p)>=2 and all(map(good,p)):return p[:-1],p[-1]
def analyze(f,mem,unsafe):
 if not good(f.name) or any(f.lineno<=a<=f.end_lineno for a in unsafe):return
 sig=signature(f,mem)
 if not sig:return
 ns=list(nodes(f.body));w=bound(ns)
 if '*'in w:return
 params=set(sig[0]+sig[1]);live={k for k in params if k not in w and good(k)}
 local=set(w)|params|{x.arg for x in (f.args.vararg,f.args.kwarg)if x}
 if mem:local.update(('self','cls'))
 return sig,local,live,consumption(ns,live),[x for x in ns if isinstance(x,ast.Call)]
def probe(arg):
 row,text,files,meta,path=arg
 if row['guard']:return row
 qs=shapes(text);row['sizes']=[len(slots(q))for q in qs];row['n']=len(files)
 if not qs:return row
 names=defaultdict(list)
 for i,q in enumerate(qs):names[q[0]].append(i)
 mods=defaultdict(list);info={};stats=Counter();tf=[Counter()for _ in files]
 entries=[];lexical=set();allowed=set();lookup={}
 for j,s in tree(files,meta,path,stats):
  goodlines=[];unsafe=set()
  for idx,t in enumerate(s.splitlines(),1):
   if lineok(t):goodlines.append(t)
   else:unsafe.add(idx)
  tf[j]=Counter(lex('\n'.join(goodlines)))
  try:root=ast.parse(s)
  except (RecursionError,ValueError,SyntaxError,OverflowError):stats['parse_skips']+=1;continue
  mods[modname(files[j])].append(j);stats['parsed']+=1
  g=bound(nodes(root.body));imp=imports(files[j],root,g)
  info[j]=imp
  for x in root.body:
   if isinstance(x,FUN) and g[x.name]==1 and '*'not in g and good(x.name):lookup[j,x.name]=(x,unsafe)
   if j>=10:continue
   defs=[x]if isinstance(x,FUN)else [k for k in x.body if isinstance(k,FUN)]if isinstance(x,ast.ClassDef)and good(x.name)else []
   for f in defs:
    if f.name not in names or not good(f.name):continue
    for qi in names[f.name]:lexical.add((qi,j))
    w=analyze(f,f is not x,unsafe)
    if not w:continue
    sig,local,live,_,calls=w
    for qi in names[f.name]:
     b=bind(sig,qs[qi])
     if not b:continue
     allowed.add((qi,j))
     slots_by_name={b[k]:idx for idx,k in enumerate(slots(qs[qi]))}
     entries.append((qi,j,slots_by_name,local,live,calls))
 def owner(p):
  cand=mods.get(p,())
  if len(cand)==1:return cand[0]
 edges=set()
 for j,items in info.items():
  if j>=10:continue
  for k,(full,_,base)in items.items():
   for pref in {base,full}:
    r=owner(pref)
    if r is not None and r!=j:edges.add((j,r))
 def target(r,n):
  f,u=lookup[r,n]
  return analyze(f,False,u)
 witnesses=set();cache={};links=set()
 for qi,j,ori,local,live,cs in entries:
  for c in cs:
   y=resolve(c,info[j],local)
   if not y:continue
   r=owner(y[0]);n=y[1]
   if r is None or j==r or(r,n)not in lookup:continue
   links.add((qi,j,r))
   if (r,n)not in cache:cache[r,n]=target(r,n)
   dest=cache[r,n]
   if not dest:continue
   sig,_,_,read,_=dest
   target_shape=callshape(c);tb=bind(sig,target_shape)
   if tb is None:continue
   actual={**dict(enumerate(c.args)),**{k.arg:k.value for k in c.keywords}}
   marks=[]
   for k,p in tb.items():
    v=actual[k]
    if isinstance(v,ast.Name)and v.id in live:marks.append((ori.get(v.id,-1),int(p in read),int(p!=v.id)))
   witnesses.add((qi,j,r,int(bool(read)),tuple(sorted(marks))))
 row.update(stats=dict(sorted(stats.items())),bm=bm25('\n'.join(t for t in text.splitlines()if lineok(t)),tf),imports=sorted(edges),named=sorted(lexical),compatible=sorted(allowed),links=sorted(links),paths=sorted(witnesses))
 return row
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(probe,cases(Path(sys.argv[1]).resolve())):print(js(row),flush=True)
