"""Read 045 candidate files as static declarations; no imports from them."""
from source import *
FUN=(ast.FunctionDef,ast.AsyncFunctionDef)
rootname=lambda b:b.id if isinstance(b,ast.Name) else b.attr if isinstance(b,ast.Attribute) else ''
def lhs(t):
 if isinstance(t,(ast.Tuple,ast.List)):
  for x in t.elts:yield from lhs(x)
 else:yield t
def stores(node,nested=False):
 for k in ast.iter_child_nodes(node):
  if isinstance(k,(*FUN,ast.ClassDef,ast.Lambda)):continue
  if isinstance(k,(ast.Assign,ast.AnnAssign)):
   for t in k.targets if isinstance(k,ast.Assign) else [k.target]:
    for x in lhs(t):
     if not nested and isinstance(x,ast.Name):yield x.id
     if nested and isinstance(x,ast.Attribute) and isinstance(x.value,ast.Name) and x.value.id in ('self','cls'):yield x.attr
  yield from stores(k,nested)
def decl(raw):
 tree=parse(raw);a=[]
 if tree is not None:
  for n in tree.body:
   if not isinstance(n,ast.ClassDef):continue
   names=set(stores(n))
   for m in n.body:
    if isinstance(m,FUN):names.add(m.name);names.update(stores(m,True))
   a.append((n.name,tuple(rootname(b) for b in n.bases),names))
 return a
def carriers(q,owners):
 groups=defaultdict(set);types=defaultdict(set)
 for r,n in re.findall(r'\b([a-zA-Z_]\w*)\.([a-zA-Z_]\w+)\b',q):
  if n not in ('py','rst','txt'):groups[r].add(n)
 # Sliding rather than disjoint extraction: foo.Receiver.attr also has Receiver.attr.
 for r,n in re.findall(r'(?=\b([a-zA-Z_]\w*)\.([a-zA-Z_]\w+)\b)',q):
  if n not in ('py','rst','txt'):groups[r].add(n)
 for v,t in re.findall(r'(?<![.\w])([a-zA-Z_]\w*)\s*=\s*(?:\w+\.)*([A-Z]\w+)\s*\(',q):
  if t in owners:types[v].add(t)
 ans=[]
 for v,members in groups.items():
  if v in owners:types[v].add(v)
  hint=next(iter(types[v])) if len(types[v])==1 else None
  if len(members)+int(bool(hint))>=2:ans.append((members,hint))
 return ans
def providers(classes):
 by=defaultdict(set)
 for k,(_,t,_,_) in enumerate(classes):by[t].add(k)
 base=[{next(iter(by[b])) for b in bases if len(by[b])==1} for _,_,bases,_ in classes]
 out=[];direct=[]
 for i,(p,t,bases,ns) in enumerate(classes):
  d={m:p for m in ns};direct.append(d.copy());seen={i};front=[i];known=set(d)
  for z in range(5):
   nextlayer={k for j in front for k in base[j]}-seen
   if not nextlayer:break
   level=defaultdict(set)
   for k in nextlayer:
    for m in classes[k][3]-known:level[m].add(k)
   for m,hits in level.items():
    if len(hits)==1:d[m]=classes[next(iter(hits))][0]
   known.update(level);seen.update(nextlayer);front=nextlayer
  out.append(d)
 return direct,out
def support(groups,classes,local,inherited,n):
 typed={t for g,t in groups if t}
 allnames=set().union(*(g for g,t in groups))
 support={k:[0.]*n for k in ['full','direct','pooled','owner','no_base','names','type']}
 def vote(name,ids):
  if ids:
   for p in sorted(ids):support[name][p]+=1/len(ids)
 def best(weight,provider):
  high=max(weight.values(),default=0)
  return {provider[k] for k,v in weight.items() if v==high} if high>=2 else set()
 for g,t in groups:
  if t:vote('type',{p for p,u,_,_ in classes if u==t})
  for word in sorted(g):
   v=[k for k,(p,u,b,h) in enumerate(classes) if word in inherited[k] and (not t or u==t)]
   score={k:len(inherited[k].keys()&g)+int(bool(t)) for k in v}
   prov={k:inherited[k][word] for k in v}
   vote('full',best(score,prov));vote('direct',set(prov.values()));vote('owner',best(score,{k:classes[k][0] for k in v}))
   vote('no_base',best({k:len(local[k].keys()&g)+int(bool(t)) for k in v if word in local[k]},prov))
   vote('names',{p for p,u,b,h in classes if word in h})
   vote('pooled',best({k:len(inherited[k].keys()&allnames)+int(classes[k][1] in typed) for k in v},prov))
 return support
cache={}
def project(case,R,P):
 q=issue(case,P);F=case['rank'];K=set(F);C=[];tf={}
 for p,b in tree(case,R):
  if p not in K or not p.endswith('.py'):continue
  k=hashlib.sha256(b).digest()
  if k not in cache:
   if len(cache)>4000:cache.clear()
   txt=b.decode('utf8',errors='replace')
   cache[k]=(decl(txt),Counter(lex(txt)))
  ds,tf[p]=cache[k]
  for u,bases,terms in ds:C.append((F.index(p),u,bases,terms))
 groups=carriers(q,{u for p,u,bases,terms in C});local,all_=providers(C)
 vote=support(groups,C,local,all_,len(F));vote['bm25']=bm(q,[tf.get(p,Counter()) for p in F])
 return dict(n=len(F),active=any(vote['full']),groups=len(groups),typed=sum(bool(t) for g,t in groups),classes=len(C),files=len(tf),vote={k:[round(t,7) for t in v] for k,v in vote.items()})
if __name__=='__main__':
 R,P=map(Path,sys.argv[1:3]);phase=sys.argv[3];m,j=map(int,sys.argv[4:6]);out={}
 for k,r in enumerate(data(R,phase)):
  if k%m!=j:continue
  out[r['iid']]=project(r,R,P)
  if len(out)%15==0:print(j,len(out),sum(z['active'] for z in out.values()),flush=True)
 write(f'class-{phase}-{j}.local',out)
