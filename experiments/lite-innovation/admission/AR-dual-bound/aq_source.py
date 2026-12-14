"""Only static local declarations; never import or execute target modules."""
from static_source import *
NEST=(*F,ast.ClassDef,ast.Lambda,ast.GeneratorExp,ast.ListComp,ast.SetComp,ast.DictComp)
PROP=re.compile(r'(?<!\w)[a-zA-Z_]\w*\.([a-zA-Z_]\w*)\b(?!\s*\()',re.ASCII)
EXTRA='django/utils/functional.py'
def own(nodes):
 for x in nodes:
  if isinstance(x,NEST):continue
  yield x
  yield from own(ast.iter_child_nodes(x))
def bindings(body):
 out=Counter()
 def visit(x):
  if isinstance(x,(*F,ast.ClassDef)):out[x.name]+=1;return
  if isinstance(x,NEST):return
  if isinstance(x,ast.alias):out[x.asname or x.name.split('.')[0]]+=1;return
  if isinstance(x,ast.Name) and isinstance(x.ctx,(ast.Store,ast.Del)):out[x.id]+=1
  if isinstance(x,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar)) and x.name:out[x.name]+=1
  if isinstance(x,(ast.Global,ast.Nonlocal)):out.update(x.names)
  for y in ast.iter_child_nodes(x):visit(y)
 for x in body:visit(x)
 return out
def imports(body):
 env={}
 for x in body:
  if isinstance(x,(ast.Import,ast.ImportFrom)):
   if isinstance(x,ast.ImportFrom) and (x.level or not x.module):continue
   for a in x.names:
    if isinstance(x,ast.ImportFrom):env[a.asname or a.name]=(x.lineno,x.module+'.'+a.name)
    else:env[a.asname or a.name.split('.')[0]]=(x.lineno,a.name if a.asname else a.name.split('.')[0])
 return env
def chain(x):
 if isinstance(x,ast.Name):return x.id
 if isinstance(x,ast.Attribute):
  v=chain(x.value)
  if v:return v+'.'+x.attr
 return ''
def valid_receiver(fn):
 z=[*fn.args.posonlyargs,*fn.args.args]
 return isinstance(fn,ast.FunctionDef) and z and z[0].arg=='self' and not bindings(fn.body)['self'] and len([q for q in z if q.arg=='self'])==1
def kind(fn,mod,cls,env,django):
 if not valid_receiver(fn):return
 if not fn.decorator_list:return 'ordinary'
 if len(fn.decorator_list)!=1:return
 if any(isinstance(v,(ast.Yield,ast.YieldFrom)) for v in own(fn.body)):return
 args=fn.args
 if len(args.posonlyargs)+len(args.args)-len(args.defaults)>1 or any(v is None for v in args.kw_defaults):return
 name=chain(fn.decorator_list[0])
 if not name:return
 stem,sep,rest=name.partition('.')
 if cls[stem] or mod['*'] or cls['*']:return
 if name=='property' and mod['property']==0:return 'property'
 if mod[stem]!=1 or stem not in env or env[stem][0]>=fn.lineno:return
 ref=env[stem][1]+sep+rest
 if ref=='builtins.property':return 'property'
 if ref=='functools.cached_property':return 'functools'
 if ref=='django.utils.functional.cached_property' and django:return 'framework'
def attribute(x):return isinstance(x,ast.Attribute) and isinstance(x.value,ast.Name) and x.value.id=='self'
def events(fn,visible):
 nodes=list(own(fn.body));callee={v.func for v in nodes if isinstance(v,ast.Call) and attribute(v.func)}
 reads=set();calls=set();writes=set();shown=set()
 for x in nodes:
  if not attribute(x):continue
  if x in callee:calls.add(x.attr)
  elif isinstance(x.ctx,ast.Load):
   reads.add(x.attr)
   if set(range(x.lineno,x.end_lineno+1))<=visible:shown.add(x.attr)
  elif isinstance(x.ctx,(ast.Store,ast.Del)):writes.add(x.attr)
 return reads,calls,writes,shown
def framework(tree):
 if tree is None:return False
 top=[c for c in tree.body if isinstance(c,ast.ClassDef) and c.name=='cached_property']
 if len(top)!=1 or bindings(tree.body)['cached_property']!=1:return False
 return sum(isinstance(q,ast.FunctionDef) and q.name=='__get__' for q in top[0].body)==1
def accept(card,fn,src):
 rows=lines(card)
 start=min([fn.lineno,*[z.lineno for z in fn.decorator_list]])
 return bool(rows) and all(start<=n<=fn.end_lineno<=len(src) and src[n-1]==s for n,s in rows)
def map_code(i,p):
 V=set(p['base']);t=p['table'];N=len(p['bound']);L=p['lib']
 selected={j for j in t if p['keys'][j][1].count('.')==1 and safe(p['keys'][j][0])}
 wanted={p['keys'][j][0] for j in selected}
 if not wanted:return {},{},Counter()
 by=defaultdict(dict)
 for j in sorted(selected|{k for k in range(N) if p['keys'][k][0] in wanted and p['keys'][k] not in V}):
  path,q=p['keys'][j]
  if q.count('.')==1:by[path][q]=j
 parse={}
 for path,b in files(i,p,wanted|{EXTRA}):
  try:
   s=b.decode('utf-8')
   if any(c in s for c in ('\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029')):continue
   tree=ast.parse(s)
  except (ValueError,SyntaxError,UnicodeError,RecursionError):continue
  parse[path]=(tree,s.splitlines())
 django=framework(parse.get(EXTRA,(None,))[0]);db={};anchors={};meta=Counter(files=len(parse))
 for path,items in sorted(by.items()):
  if path not in parse:continue
  tree,src=parse[path];mod=bindings(tree.body);env=imports(tree.body)
  for c in tree.body:
   if not isinstance(c,ast.ClassDef) or c.keywords or c.decorator_list or mod[c.name]!=1:continue
   if getattr(c,'type_params',None) or any(isinstance(v,ast.Starred) for v in c.bases):continue
   cls=bindings(c.body)
   if cls['*'] or cls['__getattribute__'] or cls['__getattr__']:continue
   no_base=not c.bases or (len(c.bases)==1 and chain(c.bases[0])=='object' and mod['object']==0)
   written=set()
   for fn in c.body:
    if not isinstance(fn,F):continue
    for x in own(fn.body):
     if attribute(x) and isinstance(x.ctx,(ast.Store,ast.Del)):written.add(x.attr)
   for fn in c.body:
    if not isinstance(fn,ast.FunctionDef):continue
    q=c.name+'.'+fn.name;j=items.get(q)
    if j is None or cls[fn.name]!=1 or not accept(L[j],fn,src):continue
    typ=kind(fn,mod,cls,env,django)
    if not typ:continue
    owner=(path,c.name)
    if j in selected:
     anchors[j]=(owner,*events(fn,{n for n,_ in lines(L[j])}))
    elif fn.name not in written:
     db[j]=(owner,fn.name,typ,no_base)
 meta['bound_anchors']=len(anchors);meta['bound_candidates']=len(db)
 return db,anchors,meta
def extract(i,p):
 db,anchors,stats=map_code(i,p);mentioned=Counter(PROP.findall(p['issue']))
 refs=Counter();allcalls=Counter()
 for ownkey,reads,calls,writes,vis in anchors.values():refs.update(reads);allcalls.update(calls)
 aux={};receivers={}
 for j,(owner,name,typ,no_base) in db.items():
  known={k for k,(c,read,call,write,vis) in anchors.items() if c==owner and name in read}
  seen={k for k in known if name in anchors[k][4]}
  explicit={k for k,(c,read,call,write,vis) in anchors.items() if c==owner and name in call}
  written=any(c==owner and name in write for c,read,call,write,vis in anchors.values())
  marked=typ!='ordinary'
  aux[j]=(len(explicit),int(marked))
  if not known:continue
  stats['implicit_member']+=1
  if explicit or written:stats['mixed']+=1;continue
  rec=dict(votes=len(known),visible=len(seen),kind=typ,no_base=bool(no_base),mentioned=bool(mentioned[name]))
  receivers[j]=rec;stats['pure']+=1
  if marked:
   stats['getter']+=1;stats['getter_'+typ]+=1;stats['getter_hidden']+=int(not seen)
   stats['getter_no_base']+=int(no_base);stats['getter_not_mentioned']+=int(not mentioned[name])
  else:stats['ordinary']+=1
 stats['competition']=int(stats['getter']>0 and stats['ordinary']>0)
 return dict(id=kh(i),counts=dict(stats),pool=sorted(receivers.items()),aux=sorted((j,*z) for j,z in aux.items() if any(z)),
             simple=[[j,refs[k[1].rsplit('.',1)[-1]],mentioned[k[1].rsplit('.',1)[-1]]] for j,k in enumerate(p['keys'][:len(p['bound'])])
               if k not in p['base'] and (k[1].rsplit('.',1)[-1] in refs or k[1].rsplit('.',1)[-1] in mentioned)])
def run():
 verify_files();check_file('AQ-concept.sha256');check_file('source.sha256')
 D=Reader();rows=[];tot=Counter();cases=Counter();tick=time.time()
 for i in sorted(D.ref):
  p=D.packet(i);r=extract(i,p);rows.append(r);tot.update(r['counts']);cases.update(k for k,v in r['counts'].items() if v)
  if len(rows)%25==0:print(len(rows),round(time.time()-tick,1),flush=True)
 f=Path('results/edges.jl');f.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows))
 out=dict(n=len(rows),digest=filehash(f),counts=dict(tot),cases=dict(cases))
 Path('results/source.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out)
if __name__=='__main__':run()
