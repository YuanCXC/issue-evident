"""DT1. Passive lookup witness audit. Python sources are data, never imported."""
from collections import Counter,defaultdict
from pathlib import Path
import ast,concurrent.futures,hashlib,io,json,re,sys,tarfile
HERE=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def init(eh):
 global s,ix
 assert __debug__ and sha(HERE/'PLAN.md')=='aa25812c1a86c2e4f7051af6a5f72e1b75215f4f2d016062319b38ffd835e3cc'
 assert sha(eh/'scan.py')=='420acdd70ff64fa91355219e2fd0b2fbcaf8e2bcda1470de8cf1b61978e558b2'
 sys.path.insert(0,str(eh))
 import scan as s
 ix=s.ix
def setup(home):
 global b,facts
 work=ix.setup(home);b=ix.b
 facts=b.table(b.blob(b.ROOT/b.D,b.PINS[b.D]),{i:1 for i,r in work if not r['guard']},lambda z:set(z['facts']))
 return work
KEY=r'[A-Za-z_][A-Za-z0-9_.-]{2,79}'
QUOTED=re.compile(r"""(?P<quote>['"\x60])(?P<key>"""+KEY+r""")(?P=quote)""")
OPTION=re.compile(r'(?<![\w.-])--('+KEY+r')(?![\w.-])')
NOTKEY=re.compile(r'(?i)(?:auth|passw|credent|secret|token|login|permis|privileg|malici|security|exploit|attac|vulnera|encrypt|decrypt|crypto|injection|session|captcha|bypass|csrf|https?|cookie|shell|command|ssh)')
def plain(k):return type(k)is str and not NOTKEY.search(k) and not ix.BANNED.match(k) and re.fullmatch(r'(?:--)?'+KEY,k)
def literals(text):
 return {k for k in [*(m['key']for m in QUOTED.finditer(text)),*(m[0]for m in OPTION.finditer(text))]if plain(k)}
def literal(n):return n.value if isinstance(n,ast.Constant) and plain(n.value)else None
def clean(k):return b.safe(k[0]) and not any(ix.BANNED.match(t) or NOTKEY.search(t) for t in k[1].split('.'))
def assign(x):
 if isinstance(x,ast.Assign)and len(x.targets)==1 and isinstance(x.targets[0],ast.Name):return x.targets[0],x.value
 if isinstance(x,ast.AnnAssign)and isinstance(x.target,ast.Name)and x.value:return x.target,x.value
 return None,None
def immediate(st,pars):
 p=pars.get(st)
 if p:
  for _,items in ast.iter_fields(p):
   if isinstance(items,list) and st in items:
    j=items.index(st)
    return items[j-1]if j else None
def stmt(x,par):
 while x in par and not isinstance(x,ast.stmt):x=par[x]
 return x if isinstance(x,ast.stmt)else None
def lookup(x):
 if isinstance(x,ast.Subscript)and isinstance(x.ctx,ast.Load):return x.value,x.slice
 if isinstance(x,ast.Call)and isinstance(x.func,ast.Attribute)and x.func.attr=='get'and len(x.args)in (1,2)and not x.keywords:
  return x.func.value,x.args[0]
 return None,None
def bindings(tree):
 bound=defaultdict(list);dynamic=False;parents={}
 for n in ast.walk(tree):
  for t in s.bindnames(n):bound[t].append(n)
  if isinstance(n,ast.Call)and isinstance(n.func,ast.Name)and n.func.id in {'exec','eval','globals','locals','vars'}:dynamic=True
  for ch in ast.iter_child_nodes(n):parents[ch]=n
 return bound,dynamic or '*'in bound,parents
def usable(tree,f,par):
 if not isinstance(f,ast.FunctionDef)or f.decorator_list:return False
 p=par[f]
 return p is tree or isinstance(p,ast.ClassDef)and par.get(p)is tree and not p.decorator_list
def ancestor(n,par):
 while n in par:
  n=par[n]
  if isinstance(n,(ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef,ast.Lambda)):return n
def ranges(nodes):
 return {i for x in nodes for i in range(x.lineno,x.end_lineno+1)}
def fully_visible_card(card,units):return ranges(units)<=card
def events(f):
 par,nodes=s.columns(f)
 local=defaultdict(list)
 for n in ast.walk(f):
  for name in s.bindnames(n):local[name].append(n)
 def prior(x):
  st=stmt(x,par)
  q=immediate(st,par)
  if not q or (q.end_lineno,q.end_col_offset)>(st.lineno,st.col_offset):return None,None,None
  target,val=assign(q)
  if not target or local[target.id]!=[target]:return None,None,None
  return target.id,val,q
 def refine(index,node):
  if (v:=literal(index)):return v,[]
  if isinstance(index,ast.Name):
   name,val,q=prior(node)
   if name==index.id and (v:=literal(val)):return v,[q]
  return None,[]
 for n in nodes:
  root,index=lookup(n)
  if root is not None:
   key,pre=refine(index,n)
   yield 'read',root,key,[*pre,n],n
  if not isinstance(n,ast.Call):continue
  root,index=lookup(n.func)
  if root is not None:
   key,pre=refine(index,n)
   yield 'call',root,key,[*pre,n],n.func
  elif isinstance(n.func,ast.Name):
   name,val,q=prior(n)
   if name!=n.func.id:continue
   root,index=lookup(val)
   if root is not None:yield 'call',root,literal(index),[q,n],val
def table_candidates(tree,f):
 for scope in (tree,f):
  for st in scope.body:
   t,mp=assign(st)
   if t is not None and isinstance(mp,ast.Dict)and not NOTKEY.search(t.id)and not ix.BANNED.match(t.id):
    yield t,mp,scope,st
def frozen(table,tree,bind,dynamic,par):
 name=table.id
 if dynamic or bind.get(name)!=[table]:return False
 for n in ast.walk(tree):
  if not isinstance(n,ast.Name)or n.id!=name or n is table:continue
  parent=par.get(n)
  if isinstance(parent,ast.Subscript)and parent.value is n and isinstance(parent.ctx,ast.Load):continue
  if isinstance(parent,ast.Attribute)and parent.value is n and parent.attr=='get':
   outer=par.get(parent)
   if isinstance(outer,ast.Call) and outer.func is parent and len(outer.args) in (1,2) and not outer.keywords:continue
  return False
 return True
def linkage(tree,f,desired,meta,card):
 bind,dynamic,par=meta
 for t,mp,scope,st in table_candidates(tree,f):
  rawkeys=[k.value if isinstance(k,ast.Constant)and type(k.value)is str else None for k in mp.keys]
  # Opaque tables and entries supply no witness.
  if any(NOTKEY.search(k)for k in rawkeys if k):continue
  for k,v in zip(rawkeys,mp.values):
   if k not in desired or not isinstance(v,ast.Name)or ix.BANNED.match(v.id) or NOTKEY.search(v.id):continue
   exact=False;fn=None
   if (None not in rawkeys and len(set(rawkeys))==len(rawkeys) and frozen(t,tree,bind,dynamic,par)
       and len(bind[v.id])==1):
    a=bind[v.id][0]
    if isinstance(a,ast.FunctionDef)and par[a]is tree and not a.decorator_list and a.end_lineno<st.lineno:
     if not any(isinstance(n,(ast.Yield,ast.YieldFrom)) for n in s.columns(a)[1]):
      fn=a;exact=True
   yield (t.id,k),v.id,fn,st,scope,exact,ranges([st])<=card
def probe(tree,f,shown,wanted,meta,ct,found):
 # Unknown dynamic names and attributes are counted solely for the loose upper layer.
 decl=defaultdict(list)
 for key,target,fn,st,scope,exact,displayed in linkage(tree,f,wanted,meta,shown):
  decl[key].append((target,fn,st,scope,exact,displayed))
  found('loose_binding',target,fn)
  if exact:found('binding',target,fn)
 ordinary=usable(tree,f,meta[2])
 for mode,root,k,units,site in events(f):
  if isinstance(root,ast.Name)and (NOTKEY.search(root.id)or ix.BANNED.match(root.id)):continue
  visible=fully_visible_card(shown,units)
  ct[mode+'_all']+=1
  if visible:ct[mode+'_visible']+=1
  if not isinstance(root,ast.Name):continue
  ct[mode+'_name']+=1
  if visible:ct[mode+'_visible_name']+=1
  if k is None:
   if visible:ct[mode+'_visible_unresolved']+=1
   continue
  if visible:ct[mode+'_visible_key']+=1
  if k not in wanted:continue
  ct[mode+'_report']+=1
  if visible:ct[mode+'_visible_report']+=1
  if not ordinary:continue
  if visible:ct[mode+'_ordinary_report']+=1
  if visible:
   for (name,key),group in decl.items():
    if key==k:
     for target,fn,st,scope,exact,displayed in group:
      if exact and (scope is tree or st.end_lineno<site.lineno):found(mode+'_any_table',target,fn)
  entries=decl.get((root.id,k),[])
  if entries and visible:ct[mode+'_visible_table']+=1
  for target,fn,st,scope,exact,displayed in entries:
   if not exact or (scope is f and st.end_lineno>=site.lineno):continue
   found(mode+'_same_hidden_or_shown',target,fn)
   if visible:
    found(mode+'_same_visible',target,fn)
    if displayed:found(mode+'_both_shown',target,fn)
def task(arg):
 i,old=arg;out={t:old[t]for t in ('k','g','guard')}
 if old['guard']:return out
 pk=ix.load(i);text=ix.issue(pk);assert not ix.PROTECT.search(text)
 lib=pk['library']+b.EXTRA[i];base=b.ORIG[i];orig=base['table']
 assert b.meter(i,text,lib,orig)==(base['sha256'],base['estimate'])
 keys,lids,by,_,_=b.batches(lib,len(pk['bound']),b.words(text));keyset={k:j for j,k in enumerate(keys)}
 assert sorted(keyset)==list(map(tuple,pk['bound']))
 wanted=literals(text)
 def locked(n):
  j=orig[n];key=keys[lids[j]]
  return n<max(10,len(pk['fallback']))or j in pk['fallback']or str(j)in facts[i]or not clean(key)or re.search(r'(?<!\w)'+re.escape(key[1].split('.')[-1])+r'(?!\w)',text)
 eligible=[pos for pos in range(len(orig))if not locked(pos)]
 costs={pos:b.costs(b.render(lib[orig[pos]],pos))for pos in eligible}
 seat=max(eligible,key=lambda n:(costs[n][0],costs[n][2],n)) if eligible else None
 caps=costs[seat]+[base['estimate']]if seat is not None else None
 seen={lids[j]for j in orig};assert len(seen)==len(orig)in (25,26)
 files=defaultdict(list);stats=Counter()
 for pos,j in enumerate(orig):
  if pos==seat:continue
  key=keys[lids[j]]
  if clean(key):files[key[0]].append(j)
  else:stats['filtered']+=1
 meta=b.CASES[i];path=b.ARCH/(i+'.tgz')
 assert path.stat().st_size<80000000
 data=b.check(path,meta['archive']);stats['archives']+=1
 opened=set();receivers=defaultdict(set);costs_by_identity={}
 with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz')as tf:
  for obj in tf:
   prefix,_,p=obj.name.partition('/')
   assert prefix==meta['repo'].split('/')[-1]+'-'+meta['commit']and '..'not in p.split('/')and not p.startswith('/')
   if p not in files or not obj.isfile()or obj.size>4000000:continue
   assert not obj.issym() and not obj.islnk()and p not in opened
   opened.add(p);stats['files']+=1;stats['bytes']+=obj.size;assert stats['bytes']<=180000000
   try:
    src=tf.extractfile(obj).read().decode('utf-8-sig')
    tree=ast.parse(src)
   except (UnicodeError,RecursionError,ValueError,SyntaxError):stats['parse_skip']+=len(files[p]);continue
   lines=src.replace('\r\n','\n').replace('\r','\n').split('\n')
   defs=defaultdict(list)
   def walk(n,parts=()):
    if isinstance(n,(*b.FN,ast.ClassDef)):
     parts=parts+(n.name,)
     if isinstance(n,b.FN):defs[n.name].append(('.'.join(parts),n))
    for z in ast.iter_child_nodes(n):walk(z,parts)
   walk(tree);binding=bindings(tree)
   def found(stage,target,fn):
    identity=(p,target);receivers[identity].add(stage)
    if fn is None or identity in costs_by_identity:return
    record=dict(bound=False,outside=False,raw=None,fit=None)
    costs_by_identity[identity]=record
    j=keyset.get(identity)
    if j is None or not clean(identity):return
    verified=b.bind(lines,defs,identity,[lib[j]])
    if verified is not fn:return
    record['bound']=True
    if j in seen:return
    record['outside']=True
    if seat is None:return
    a=b.costs(b.render(lib[j],seat));record['raw']=a
    if any(x>y for x,y in zip(a,caps)):return
    trial=orig.copy();trial[seat]=j
    assert trial[:10]==orig[:10]and len({lids[q]for q in trial})==len(orig) and seat>=10 and not locked(seat)
    h,total=b.meter(i,text,lib,trial);assert h!=base['sha256']
    if total<=caps[3]:record['fit']=a+[total]
   for j in files[p]:
    f=b.bind(lines,defs,keys[lids[j]],[lib[j]])
    if f is None:stats['unbound']+=1;continue
    stats['cards']+=1
    probe(tree,f,set(lib[j]['source_lines']),wanted,binding,stats,found)
   if len(opened)==len(files):break
 stats['missing']=sum(len(files[p])for p in files.keys()-opened)
 assert sum(stats[k]for k in ('filtered','parse_skip','unbound','cards','missing'))==len(orig)-(seat is not None)
 out.update(width=len(orig),nkeys=len(wanted),caps=caps,counts=dict(stats),choices=[dict(flags=sorted(flags),cost=costs_by_identity.get(key))for key,flags in sorted(receivers.items())])
 return out
if __name__=='__main__':
 init(Path(sys.argv[2]).resolve())
 work=setup(Path(sys.argv[1]).resolve())
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(task,work):print(b.js(row),flush=True)
