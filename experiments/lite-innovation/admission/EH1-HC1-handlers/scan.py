"""Idempotent, passive, anonymous EH1 + HC1 feasibility collector. No scores."""
from pathlib import Path
from collections import defaultdict,Counter
import ast, concurrent.futures, hashlib, io, itertools, json, re, sys, tarfile
HERE=Path(__file__).resolve().parent
def sha(f):return hashlib.sha256((HERE/f).read_bytes()).hexdigest()
assert sha('intake.py')=='8993e891bb0e94e44ad7ae64779bce65f8c067f70c1ae48232a82e45ec6150a2'
assert sha('PLAN_HC1.md')=='1a5590ccb8874376c1912394b43393158e4c011fdfafe561dfdece8513a34c07'
sys.path.insert(0,str(HERE))
import intake as ix
PARENT={'IndexError':'LookupError','KeyError':'LookupError','NotImplementedError':'RuntimeError','ZeroDivisionError':'ArithmeticError','UnboundLocalError':'NameError','RecursionError':'RuntimeError'}
ALL=ix.NAMES|{'BaseException','Exception'}
NEST=(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)
def bindnames(x):
 if isinstance(x,(ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef)):yield x.name
 elif isinstance(x,ast.Name) and isinstance(x.ctx,(ast.Store,ast.Del)):yield x.id
 elif isinstance(x,(ast.Global,ast.Nonlocal)):yield from x.names
 elif isinstance(x,ast.alias):yield x.asname or x.name.split('.')[0]
 elif isinstance(x,(ast.arg,ast.ExceptHandler,ast.MatchStar,ast.MatchAs)):
  n=getattr(x,'arg',None)or getattr(x,'name',None)
  if n:yield n
 elif isinstance(x,ast.MatchMapping) and x.rest:yield x.rest
def bound(x):
 # Conservative: even unrelated writes and stars disable the corresponding dispatch.
 names=set()
 for n in ast.walk(x):
  names.update(bindnames(n))
  if isinstance(n,ast.Call)and isinstance(n.func,ast.Name)and n.func.id in ('exec','eval','globals','vars'):names.add('*')
 return names
def columns(f):
 parent={};seen=[]
 def visit(n):
  for x in ast.iter_child_nodes(n):
   parent[x]=n
   if not isinstance(x,NEST):
    seen.append(x);visit(x)
 for stmt in f.body:
  if isinstance(stmt,NEST):continue
  parent[stmt]=f;seen.append(stmt);visit(stmt)
 return parent,seen
def context(x,par):
 frames=[];bad=False
 while x in par:
  p=par[x]
  if isinstance(p,(ast.With,ast.AsyncWith,ast.TryStar)):bad=True
  if isinstance(p,ast.Try):
   if p.finalbody:bad=True
   if x in p.body:frames.append(p)
  x=p
 return frames,bad
def match(h,typ,shadow):
 if h.type is None:return True
 raw=h.type.elts if isinstance(h.type,ast.Tuple)else [h.type]
 if not raw or not all(isinstance(a,ast.Name) and a.id in ALL-shadow for a in raw):return None
 return any(a.id in {typ,PARENT.get(typ),'BaseException','Exception'} for a in raw)
def nearest(frames,typ,shadow):
 if '*'in shadow or typ in shadow:return None
 for tr in frames:
  for h in tr.handlers:
   m=match(h,typ,shadow)
   if m is None:return None
   if m:return (tr,h)
 return False
def typeref(x):
 if isinstance(x,ast.Call):x=x.func
 if isinstance(x,ast.Name):return x.id
def dispatch(x):
 if isinstance(x,ast.Raise):
  name=typeref(x.exc)
  return {name} if name in ix.NAMES else set()
 if isinstance(x,ast.Call):return ix.NAMES
 if isinstance(x,ast.Subscript):return {'TypeError','KeyError','IndexError'}
 if isinstance(x,ast.Attribute):return {'AttributeError'}
 if isinstance(x,ast.BinOp):
  return {'TypeError','ZeroDivisionError'} if isinstance(x.op,(ast.FloorDiv,ast.Div,ast.Mod)) else {'TypeError'}
 return set()
def simple(x):return x is None or isinstance(x,(ast.Constant,ast.Name))
def role(h,shadow):
 if len(h.body)!=1:return None
 s=h.body[0]
 if isinstance(s,ast.Raise):
  if s.exc is None or isinstance(s.exc,ast.Name)and s.exc.id==h.name:return ('reraise','')
  t=typeref(s.exc)
  if t in ix.NAMES-shadow and '*' not in shadow:
   if isinstance(s.exc,ast.Call) and (s.exc.keywords or any(not simple(a)for a in s.exc.args)):return None
   if not simple(s.cause):return None
   return ('wrap',t)
 if isinstance(s,(ast.Continue,ast.Break)):return ('fallback','')
 if isinstance(s,ast.Return) and simple(s.value):return ('fallback','')
 if isinstance(s,ast.Pass) or (isinstance(s,ast.Assign)and all(isinstance(t,ast.Name)for t in s.targets)and simple(s.value)):return ('swallow','')
 return None
def routes(f,shadow):
 par,nodes=columns(f);paths=[]
 uncertain=not isinstance(f,ast.FunctionDef) or any(isinstance(n,(ast.Yield,ast.YieldFrom,ast.Await))for n in nodes)
 for x in nodes:
  typ=dispatch(x)
  if not typ:continue
  frames,bad=context(x,par)
  if not frames:continue
  pairs={t:nearest(frames,t,shadow) for t in typ} if not bad and not uncertain else {}
  paths.append((x,frames,pairs))
 return nodes,paths
def exact(n,h):
 return h.type is not None and any(isinstance(a,ast.Name) and a.id==n for a in ast.walk(h.type))
def nominal(f,shadow,names,strict,nodes,paths,lines):
 s=set()
 if names & set(ix.TYPES.findall('\n'.join(lines[f.lineno-1:f.end_lineno]))):s.add('name')
 if any(isinstance(x,ast.Raise) and typeref(x.exc) in names for x in nodes):s.add('raise')
 if any(isinstance(x,ast.ExceptHandler) and any(exact(n,x)for n in names)for x in nodes):s.add('simple')
 for x,frames,pairs in paths:
  for n,pair in pairs.items():
   if n not in names or not pair:continue
   tr,h=pair
   s.add('scope')
   if role(h,shadow):s.add('known')
 if strict: # Real observations only. Never infer a described behaviour from the code alone.
  for n,r,t in strict:
   if r=='uncaught':continue
   def agrees(h):
    a=role(h,shadow)
    return bool(a and (r=='catch'or a==(r,t)))
   if any(isinstance(h,ast.ExceptHandler)and match(h,n,shadow)is True and agrees(h)for h in nodes):s.add('drop_scope')
   for x,frames,pairs in paths:
    if not pairs.get(n):continue
    tr,h=pairs[n]
    s.add('drop_role')
    if agrees(h):s.add('full')
 return sorted(s)
def span(x):return set(range(x.lineno,x.end_lineno+1))
def costs_for_hc(f,card,paths,shadow,lines,ctx,seat):
 visible=set(card['source_lines']);q=ctx['q']
 stats=Counter();seen=set();fits=[]
 doc=None
 if f.body and isinstance(f.body[0],ast.Expr)and isinstance(f.body[0].value,ast.Constant)and isinstance(f.body[0].value.value,str) and f.body[0].lineno==f.body[0].end_lineno:
  doc=f.body[0].lineno
 # Do not remove comment-looking fragments of executable string constants.
 strings=set()
 for n in ast.walk(f):
  if isinstance(n,(ast.Constant,ast.JoinedStr))and getattr(n,'end_lineno',0)>getattr(n,'lineno',0):strings |= span(n)
 donors=[u for u in sorted(visible)if u not in strings and (u==doc or not lines[u-1].strip()or lines[u-1].lstrip().startswith('#')) and not b.words(lines[u-1])&q]
 for x,frames,pairs in paths:
  stats['protected_op']+=1
  if not span(x)<=visible:continue
  stats['shown']+=1
  if not any(h.lineno not in visible and h.body[0].lineno not in visible for tr in frames for h in tr.handlers):continue
  stats['branch_unseen']+=1
  if not b.words(ast.unparse(x)) & q:continue
  stats['anchored']+=1
  if not pairs or any(v is None for v in pairs.values()):continue
  opts={v for v in pairs.values()if v}
  if len(opts)!=1:continue
  tr,h=next(iter(opts))
  if h.lineno in visible or h.body[0].lineno in visible:continue
  stats['unique_handler']+=1
  if set(ctx['names']) & {t for t,v in pairs.items()if v}:stats['named_subset']+=1
  # One syntactic destination for the caught alternatives, not all runtime faults.
  if not role(h,shadow):continue
  action=h.body[0]
  if action.lineno==h.lineno or action.end_lineno!=action.lineno:continue
  if h.type and h.type.end_lineno!=h.lineno:continue
  if not re.fullmatch(r'\s*try\s*:\s*(?:#.*)?',lines[tr.lineno-1]):continue
  if not re.fullmatch(r'\s*except\b.*:\s*(?:#.*)?',lines[h.lineno-1]):continue
  if not re.fullmatch(r'\s*'+re.escape(ast.get_source_segment(ctx['src'],action)or'\0')+r'\s*(?:#.*)?',lines[action.lineno-1]):continue
  stats['resolved']+=1
  # Map all nested sites in a card to one outgoing packet if the displayed change is identical.
  add=frozenset({tr.lineno,h.lineno,action.lineno}-visible)
  if add in seen:continue
  seen.add(add)
  if len(add)>3 or not add:continue
  stats['distinct']+=1
  if len(donors)<len(add):continue
  stats['donorable']+=1
  old=b.render(card,seat)
  limits=b.costs(old)+[ctx['base']['estimate']]
  for drop in itertools.combinations(donors,len(add)):
   final=sorted(visible-set(drop)|add)
   assert len(final)==len(visible)and span(x)<=set(final) and {tr.lineno,h.lineno,action.lineno}<=set(final)
   altered=dict(card);altered.update(source_lines=final,text='\n'.join(f'{n}: {lines[n-1]}'for n in final))
   cost=b.costs(b.render(altered,seat))
   if not all(o<=u for o,u in zip(cost,limits)):continue
   lib=ctx['lib'];table=list(ctx['orig']);table[seat]=len(lib)
   pm,pt=b.meter(ctx['iid'],ctx['text'],lib+[altered],table)
   if pt>limits[-1]:continue
   assert pm!=ctx['base']['sha256'] and altered['key']==card['key']
   stats['fit']+=1
   fits.append(dict(added=len(add),dropped=len(drop),actual=cost+[pt],caps=limits))
   break
 return dict(stats),fits
def inspect(ctx):
 i=ctx['iid'];meta=b.CASES[i];f=b.ARCH/(i+'.tgz')
 assert f.stat().st_size<80000000
 raw=b.check(f,meta['archive'])
 k=ctx['keys'];lib=ctx['lib'];by=ctx['by'];stats=Counter(archives=1)
 vis=ctx['vis'];names=ctx['names'];pool=set(range(len(k)))if names else set(vis)
 files=defaultdict(list)
 for r in sorted(pool):
  path,qn=k[r]
  if not b.safe(path)or any(ix.BANNED.match(t) for t in qn.split('.')):stats['filtered']+=1;continue
  files[path].append(r)
 seen=set();eh={};hc=[]
 with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz')as tf:
  for obj in tf:
   root,_,p=obj.name.partition('/')
   assert root==meta['repo'].split('/')[-1]+'-'+meta['commit']and '..'not in p.split('/')and not p.startswith('/')
   if p not in files or not obj.isfile()or obj.size>4000000:continue
   assert p not in seen and not obj.issym() and not obj.islnk()
   seen.add(p);stats['bytes']+=obj.size;assert stats['bytes']<=180000000
   try:
    src=tf.extractfile(obj).read().decode('utf-8-sig');tree=ast.parse(src)
   except (SyntaxError,UnicodeError,RecursionError,ValueError):
    stats['parse_skip']+=len(files[p]);continue
   lines=src.replace('\r\n','\n').replace('\r','\n').split('\n')
   lookup=defaultdict(list)
   def walk(n,path=()):
    if isinstance(n,(*b.FN,ast.ClassDef)):
     path=path+(n.name,)
     if isinstance(n,b.FN):lookup[n.name].append(('.'.join(path),n))
    for ch in ast.iter_child_nodes(n):walk(ch,path)
   walk(tree);shadow=bound(tree)
   stats['files']+=1
   for r in files[p]:
    f=b.bind(lines,lookup,k[r],[lib[j]for j in by[r]])
    if f is None:stats['ambiguous']+=1;continue
    stats['verified']+=1
    if r in vis:stats['cards']+=1
    nodes,paths=routes(f,shadow)
    if names:
     kinds=nominal(f,shadow,names,ctx['strict'],nodes,paths,lines)
     if kinds:eh[r]=kinds
    if r in vis and paths:
     seat=vis[r];card=lib[ctx['orig'][seat]];ctx['src']=src
     nums,fits=costs_for_hc(f,card,paths,shadow,lines,ctx,seat)
     hc.append(dict(c=nums,fits=fits))
   if len(seen)==len(files):break
 stats['missing']=sum(len(files[p])for p in files.keys()-seen)
 assert sum(stats[t]for t in ('verified','filtered','missing','parse_skip','ambiguous'))==len(pool)
 return dict(stats),eh,hc
def project(arg):
 i,row=arg
 if row['guard']:return row
 pk=ix.load(i);text=ix.issue(pk);assert not ix.PROTECT.search(text)
 names,_,_,strict=ix.signals(text);assert len(names)==row['types']
 lib=pk['library']+b.EXTRA[i];q=b.words(text)
 keys,lids,by,_,rare=b.batches(lib,len(pk['bound']),q)
 assert sorted(set(keys))==list(map(tuple,pk['bound']))
 base=b.ORIG[i];orig=base['table'];edits=b.Q[i]['swaps']
 assert b.meter(i,text,lib,orig)==(base['sha256'],base['estimate'])
 table=list(orig);vis={lids[j]:pos for pos,j in enumerate(orig)}
 assert len(vis)==len(orig)
 for pos,card in edits:table[pos]=card
 assert b.meter(i,text,lib,table)==(b.Q[i]['hash'],b.Q[i]['tokens'])
 assert len({lids[c]for c in table})==len(orig)
 ctx=dict(iid=i,text=text,names=names,strict=strict,lib=lib,q=q,keys=keys,by=by,base=base,orig=orig,vis=vis)
 stats,eh,hc=inspect(ctx)
 row.update(stats=stats,hc=hc,eh=[],original_cards=len(orig))
 if len(edits)==2:
  seat=edits[1][0];caps=b.costs(b.render(lib[orig[seat]],seat))+[base['estimate']]
  first=lids[edits[0][1]];qid=lids[edits[1][1]]
  assert first!=qid and first not in vis and qid not in vis
  row.update(caps=caps)
 for r,kinds in sorted(eh.items()):
  rec=dict(features=kinds,orig=int(r in vis),incumbent=int(len(edits)==2 and r==qid),first=int(len(edits)==2 and r==first),meter=None)
  if len(edits)==2 and not rec['orig']and not rec['first']:
   allow=b.legal(lib,by[r],seat,caps[:3],rare)
   if allow:
    card,_,_=allow;t=table.copy();t[seat]=card
    assert len({lids[c]for c in t})==len(orig)and t[edits[0][0]]==edits[0][1]
    cost=b.costs(b.render(lib[card],seat))
    total=b.meter(i,text,lib,t)[1]
    if total<=caps[3]:
     assert all(a<=z for a,z in zip(cost,caps))
     rec['meter']=cost+[total]
  row['eh'].append(rec)
 # A directional observation is a hard prerequisite. No ranking implementation if none.
 assert not strict
 return row
if __name__=='__main__':
 work=ix.setup(Path(sys.argv[1]).resolve())
 b=ix.b
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(project,work):print(b.js(row),flush=True)
