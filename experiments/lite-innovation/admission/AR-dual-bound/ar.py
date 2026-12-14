"""AR static opportunity check, not a ranker. Only pre-fix data and metadata."""
from aq_source import *
TRIG=re.compile(r'\b(?:clip(?:s|ped|ping)?|clamp(?:s|ed|ing)?|crop(?:s|ped|ping)?|filter(?:s|ed|ing)?|truncat(?:e|es|ed|ing|ion)|out[\s-]+of[\s-]+(?:range|bounds)|(?:lower|upper)[\s-]+bounds?)\b',re.I)
LT=(ast.Lt,ast.LtE);GT=(ast.Gt,ast.GtE)
def direction(op):return -1 if isinstance(op,LT) else 1 if isinstance(op,GT) else 0
def endpoint(node,refs):
 if attribute(node) and isinstance(node.ctx,ast.Load):return refs.get(('field',node.attr))
 if isinstance(node,ast.Call) and not node.args and not node.keywords and attribute(node.func):return refs.get(('call',node.func.attr))
def variable(x,names):return isinstance(x,ast.Name) and x.id!='self' and x.id in names
def side(x,refs,names):
 if not isinstance(x,ast.Compare) or len(x.ops)!=1:return
 d=direction(x.ops[0]);a=x.left;b=x.comparators[0]
 if not d:return
 if variable(a,names) and (z:=endpoint(b,refs)) is not None:return a.id,d,z
 if variable(b,names) and (z:=endpoint(a,refs)) is not None:return b.id,-d,z
def minmax(x):
 return isinstance(x,ast.Call) and len(x.args)==2 and not x.keywords and isinstance(x.func,ast.Name) and x.func.id in ('min','max')
def dual(node,refs,names,plain):
 if isinstance(node,ast.Compare) and len(node.ops)==2 and variable(node.comparators[0],names):
  l=endpoint(node.left,refs);h=endpoint(node.comparators[1],refs);s=direction(node.ops[0])
  if l is not None and h is not None and l!=h and s and s==direction(node.ops[1]):return (l,h) if s<0 else (h,l)
 if isinstance(node,ast.BoolOp) and len(node.values)==2:
  a,b=(side(v,refs,names) for v in node.values)
  if a and b and a[0]==b[0] and a[1]==-b[1] and a[2]!=b[2]:
   low=(a[1]==1)==isinstance(node.op,ast.And)
   return (a[2],b[2]) if low else (b[2],a[2])
 if plain and minmax(node):
  for inner,last in (node.args,node.args[::-1]):
   e=endpoint(last,refs)
   if e is None or not minmax(inner) or inner.func.id==node.func.id:continue
   for v,first in (inner.args,inner.args[::-1]):
    j=endpoint(first,refs)
    if j is not None and j!=e and variable(v,names):return (j,e) if node.func.id=='min' else (e,j)
def emitted(fn):return any(isinstance(n,ast.Return) and n.value is not None for n in own(fn.body)) and not any(isinstance(n,(ast.Yield,ast.YieldFrom)) for n in own(fn.body))
def has_args(fn):
 a=fn.args
 return len(a.posonlyargs)+len(a.args)-len(a.defaults)>1 or any(x is None for x in a.kw_defaults)
def values(fn):
 args=fn.args;fields={t.arg for t in args.posonlyargs+args.args+args.kwonlyargs}
 assigned={n.id for n in own(fn.body) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
 return fields|assigned
def writers(c):
 notes=defaultdict(list)
 for fn in c.body:
  if not isinstance(fn,F):continue
  for stmt in own(fn.body):
   if isinstance(stmt,ast.Assign) and len(stmt.targets)==1:t=stmt.targets[0]
   elif isinstance(stmt,ast.AnnAssign) and stmt.value is not None:t=stmt.target
   else:t=None
   if attribute(t):notes[t.attr].append((fn.name,t))
 counts=Counter()
 for fn in c.body:
  if isinstance(fn,F):
   for n in ast.walk(fn):
    if attribute(n) and isinstance(n.ctx,(ast.Store,ast.Del)):counts[n.attr]+=1
 return {z:vs[0][0] for z,vs in notes.items() if len(vs)==counts[z]==1},counts
def prepare(p):
 owners=defaultdict(list);other=defaultdict(list)
 for seat,j in enumerate(p['table']):
  path,n=p['keys'][j]
  if n.count('.')==1 and safe(path):owners[path,n.split('.')[0]].append((seat,j))
 for j,(path,n) in enumerate(p['keys'][:len(p['bound'])]):
  if n.count('.')==1 and (path,n) not in p['base']:other[path,n.split('.')[0]].append(j)
 return {key:(z,other[key]) for key,z in owners.items() if len(z)>=2 and other[key]}
def tables(p,pairs,filename,src,tree,c):
 key=filename,c.name
 if key not in pairs:return
 mod=bindings(tree.body);cls=bindings(c.body);env=imports(tree.body)
 if c.decorator_list or c.keywords or mod[c.name]!=1 or mod['*'] or cls['*'] or cls['__getattribute__'] or cls['__getattr__']:return
 if any(isinstance(v,ast.Starred) for v in c.bases) or getattr(c,'type_params',None):return
 keep,hidden=pairs[key];D={p['keys'][j][1].split('.')[-1]:(seat,j) for seat,j in keep}
 new={p['keys'][j][1].split('.')[-1]:j for j in hidden}
 present={};outputs=[];refs={};writes,counts=writers(c);L=p['lib']
 for fn in c.body:
  if not isinstance(fn,ast.FunctionDef) or cls[fn.name]!=1:continue
  name=fn.name
  if name not in D and name not in new:continue
  typ=kind(fn,mod,cls,env,False)
  if not typ:continue
  if name in D:
   seat,j=D[name]
   if not accept(L[j],fn,src):continue
   present[name]=seat
   if not counts[name] and emitted(fn) and not has_args(fn):refs['call' if typ=='ordinary' else 'field',name]=seat
  else:
   j=new[name]
   if accept(L[j],fn,src):outputs.append((fn,j))
 for name,source in writes.items():
  if not cls[name] and source in present:refs['field',name]=present[source]
 return present,refs,outputs,mod
def cost(p,m,j,endpoints):
 t=p['table'];L=p['lib'];offer={n:scalar(render(L[k],n),m) for n,k in enumerate(t) if n>=10 and n not in endpoints and not locked(p,n)}
 if not offer:return False
 n=max(offer,key=lambda n:(offer[n][0],offer[n][2],n))
 z=scalar(render(L[j],n),m)
 if z[0]==0 or not fits(z,offer[n]):return False
 w=t.copy();w[n]=j;assert len({p['keys'][x] for x in w})==len(t)
 assert all(w[e]==t[e] for e in endpoints)
 _,cap=m.meter(p['iid'],p['issue'],L,w)
 return cap<=p['estimate']
def examine(i,p,m):
 stat=Counter()
 if not TRIG.search(p['issue']):return stat
 stat['intent']=1
 groups=prepare(p)
 stat['class_with_two_seats_and_outside']=len(groups)
 if not groups:return stat
 for path,b in files(i,p,{fp for fp,k in groups}):
  try:
   text=b.decode('utf-8')
   if any(c in text for c in ('\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029')):continue
   tree=ast.parse(text);src=text.splitlines()
  except (UnicodeError,SyntaxError,ValueError,RecursionError):continue
  for c in tree.body:
   if not isinstance(c,ast.ClassDef):continue
   q=tables(p,groups,path,src,tree,c)
   if not q:continue
   members,refs,outputs,mod=q
   if len(members)<2 or not outputs:continue
   stat['classes_verified']+=1;stat['receivers_verified']+=len(outputs)
   if len(set(refs.values()))<2:continue
   stat['classes_two_providers']+=1
   for fn,j in outputs:
    vis={n for n,w in lines(p['lib'][j])}
    names=values(fn);local=bindings(fn.body);free=not any(mod[x] or local[x] or x in names for x in ('min','max'))
    nodes=list(own(fn.body))
    quoted=[x for x in nodes if hasattr(x,'lineno') and hasattr(x,'end_lineno') and set(range(x.lineno,x.end_lineno+1))<=vis]
    def endpoints(ns):
     calls={x.func for x in ns if isinstance(x,ast.Call)}
     return {k for x in ns if x not in calls and (k:=endpoint(x,refs)) is not None}
    ids=endpoints(quoted)
    stat['at_least_one_visible']+=int(bool(ids))
    stat['two_visible_not_directional']+=int(len(ids)>=2)
    both=any(isinstance(x,(ast.Compare,ast.BoolOp,ast.Call)) and len(endpoints(list(own([x]))))>=2 for x in quoted)
    stat['two_one_expression']+=int(both)
    signed={z for x in quoted if (z:=dual(x,refs,names,free))}
    if signed:
     assert both and len(ids)>=2
     stat['signed']=stat['signed']+1
     stat['fits']+=int(any(cost(p,m,j,pair) for pair in signed))
 return stat
def run():
 verify_files();check_file('AR-concept.sha256');check_file('probe.sha256')
 d=Reader();rows=[];tot=Counter();cases=Counter()
 for i in sorted(d.ref):
  p=d.packet(i);g=examine(i,p,d.m);rows.append(dict(id=kh(i),steps=dict(g)));tot.update(g);cases.update(q for q,v in g.items() if v)
  if len(rows)%25==0:print(len(rows),flush=True)
 f=Path('results/eligibility.jl');f.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows))
 for k in ('intent','class_with_two_seats_and_outside','classes_verified','receivers_verified','classes_two_providers','at_least_one_visible','two_visible_not_directional','two_one_expression','signed','fits'):tot[k]+=0
 a=dict(n=len(rows),digest=filehash(f),counts=tot,cases={k:cases[k] for k in tot},pass_gate=cases['fits']>=8)
 Path('results/census.json').write_text(json.dumps(a,indent=1,sort_keys=True)+'\n');print(a)
if __name__=='__main__':run()
