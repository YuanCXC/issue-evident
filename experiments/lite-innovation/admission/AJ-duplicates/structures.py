"""Static pre-fix program structures only; no dynamic import of target code."""
from static_source import *
def visit(fn,visible,query):
 edges=Counter();mentions=set()
 nodes=fn.body
 if nodes and isinstance(nodes[0],ast.Expr) and isinstance(nodes[0].value,ast.Constant) and isinstance(nodes[0].value.value,str):nodes=nodes[1:]
 def term(t):
  return type(t).__name__+(':'+type(t.value).__name__ if isinstance(t,ast.Constant) else '')
 def process(t):
  if isinstance(t,(*F,ast.ClassDef,ast.Lambda)):return
  if isinstance(t,(ast.Name,ast.Attribute,ast.keyword,ast.arg,ast.Constant)):
   if isinstance(t,ast.Attribute):
    shown=t.end_lineno in visible;value=t.attr
   elif isinstance(t,ast.keyword):shown=t.lineno in visible;value=t.arg or ''
   elif isinstance(t,ast.Name):shown=t.lineno in visible;value=t.id
   elif isinstance(t,ast.arg):shown=t.lineno in visible;value=t.arg
   else:shown=all(n in visible for n in range(t.lineno,t.end_lineno+1));value=t.value if isinstance(t.value,str) else ''
   if shown:mentions.update(words(value)&query)
  for field,v in ast.iter_fields(t):
   for node in v if isinstance(v,list) else (v,):
    if isinstance(node,ast.AST) and not isinstance(node,(ast.expr_context,ast.Lambda,*F,ast.ClassDef)):
     edges[(term(t),field,term(node))]+=1;process(node)
 for stmt in nodes:
  if not isinstance(stmt,(*F,ast.ClassDef)):
   edges[('root','body',term(stmt))]+=1;process(stmt)
 for arg in [*fn.args.posonlyargs,*fn.args.args,*fn.args.kwonlyargs,fn.args.vararg,fn.args.kwarg]:
  if arg and arg.lineno in visible:mentions.update(words(arg.arg)&query)
 return edges,mentions
def similar(a,b):
 na=sum(a.values());nb=sum(b.values())
 return min(na,nb)>=3 and 3*sum((a&b).values())>=na+nb
def separated(x,y):
 return x['key']!=y['key'] and (x['key'][0]!=y['key'][0] or x['hi']<y['lo'] or y['hi']<x['lo'])
def projection(i,p,ids):
 db={};query=words(p['issue']);by=defaultdict(set)
 for j in ids:
  f=p['keys'][j][0]
  if safe(f):by[f].add(j)
 for path,b in files(i,p,set(by)):
  try:
   text=b.decode('utf-8');src=text.splitlines()
   if any(c in text for c in ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")):continue
   tree=all_functions(text)
  except (SyntaxError,UnicodeError,ValueError,RecursionError):continue
  for j in sorted(by[path]):
   k=p['keys'][j];card=p['lib'][j];e=lines(card);visible={n for n,_ in e}
   if not e or not all(0<ln<=len(src) and src[ln-1]==w for ln,w in e):continue
   choices=[fn for fn in tree.get(k[1],()) if any(fn.lineno<=l<=fn.end_lineno for l in visible)]
   if len(choices)!=1:continue
   fn=choices[0];edges,cues=visit(fn,visible,query)
   cue_all=shown(render(card,0))&query; cues&=cue_all
   db[j]=dict(key=k,lo=fn.lineno,hi=fn.end_lineno,edges=edges,code=cues,text=cue_all)
 return db
def slots(p,db):
 t=p['table'];q=words(p['issue'])
 support=[shown(render(p['lib'][j],n))&q for n,j in enumerate(t)]
 info={};c=Counter()
 for n,j in enumerate(t):
  if locked(p,n):continue
  c['mutable']+=1
  if j not in db:continue
  c['resolved']+=1
  if not db[j]['code']:continue
  c['has_code']+=1
  if not support[n]<=set.union(*[u for k,u in enumerate(support) if n!=k]):continue
  c['all_preserved']+=1
  referrals=[k for k,idx in enumerate(t) if k!=n and idx in db and separated(db[j],db[idx]) and db[j]['code']<=db[idx]['code']]
  if not referrals:continue
  c['matching_peer']+=1
  twins=[k for k in referrals if similar(db[j]['edges'],db[t[k]]['edges'])]
  if twins:info[n]=twins;c['near_duplicate']+=1
 return info,c
