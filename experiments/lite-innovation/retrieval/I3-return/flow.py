"""Syntactic calls: local definitions, current class, explicit module aliases. No execution."""
import ast,functools
from collections import defaultdict
def module_aliases(t):
 d=defaultdict(set)
 for s in t.body:
  if isinstance(s,ast.ImportFrom):
   for x in s.names:
    if x.name!='*':d[x.asname or x.name].add((s.level,tuple((s.module or '').split('.')) if s.module else (),x.name))
  elif isinstance(s,ast.Import):
   for x in s.names:
    d[x.asname or x.name.split('.')[0]].add((0,tuple(x.name.split('.')) if x.asname else (x.name.split('.')[0],),None))
 return {k:next(iter(v)) if len(v)==1 else None for k,v in d.items()}
def result_edges(fn,scope,aliases):
 contacts=set();links=set();todo=[fn];node_names={}
 def symbol(t):
  if t is None or not isinstance(t,ast.Call):return None
  if t in node_names:return node_names[t]
  f=t.func;trail=[]
  while isinstance(f,ast.Attribute):trail.append(f.attr);f=f.value
  if not isinstance(f,ast.Name):return None
  trail.reverse();name=f.id
  if name in ('self','cls') and len(trail)==1 and scope:y=(-1,(),'.'.join((*scope,trail[0])))
  elif name in aliases:
   r=aliases[name]
   if r is None:return None
   lev,mod,sym=r;parts=list(mod)+([sym] if sym else [])+trail
   if not parts:return None
   y=(lev,tuple(parts[:-1]),parts[-1])
  elif not trail:y=(-1,(),name)
  else:return None
  node_names[t]=y;return y
 def args(z):
  yield from z.args
  for k in z.keywords:yield k.value
 def link(a,b):
  if a and b and a!=b:links.add((a,b))
 while todo:
  e=todo.pop()
  if isinstance(e,ast.Call):
   b=symbol(e)
   if b:
    contacts.add(b)
    for v in args(e):
     if isinstance(v,ast.Call):link(symbol(v),b)
  for attr,seq in ast.iter_fields(e):
   if attr not in {'body','orelse','finalbody'} or not isinstance(seq,list):continue
   for x,y in zip(seq,seq[1:]):
    if not isinstance(x,(ast.Assign,ast.AnnAssign)) or not isinstance(y,(ast.Assign,ast.AnnAssign,ast.Expr,ast.Return)):continue
    if not isinstance(x.value,ast.Call) or not isinstance(y.value,ast.Call):continue
    dest=([x.target] if isinstance(x,ast.AnnAssign) else x.targets)
    if len(dest)!=1 or not isinstance(dest[0],ast.Name):continue
    if any(isinstance(z,ast.Name) and z.id==dest[0].id for z in args(y.value)):link(symbol(x.value),symbol(y.value))
  for child in ast.iter_child_nodes(e):
   if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
   todo.append(child)
 return tuple(contacts),tuple(links)
def evidence(D,order,B):
 # Resolve only to unique definitions in the current pre-fix snapshot and old pool.
 mods=defaultdict(set)
 for p,q in B & D.keys():
  parts=p[:-3].split('/')
  if parts[-1]=='__init__':parts=parts[:-1]
  if parts and parts[0]=='src':parts=parts[1:]
  mods[tuple(parts),q].add((p,q))
 @functools.lru_cache(None)
 def resolve(p,s):
  level,parts,leaf=s
  if level<0:
   if (p,leaf) in B and (p,leaf) in D:return p,leaf
   return None
  if level:
   base=p[:-3].split('/')[:-1]
   if base and base[0]=='src':base=base[1:]
   if level>len(base):return None
   parts=tuple(base[:len(base)-level+1])+parts
  c=mods.get((parts,leaf),())
  return next(iter(c)) if len(c)==1 else None
 marks={};degrees={}
 for k in order:
  a,b=D[k][5];p=k[0]
  if not a:continue
  m={sym:resolve(p,sym) for sym in a};v=set(m.values())-{None}
  if not v:continue
  degrees[k]=len(v)
  if len(v)>=2 and b:
   e={(m[x],m[y]) for x,y in b if m.get(x) and m.get(y) and m[x]!=m[y]}
   if e:marks[k]=len(e)
 return marks,degrees
