"""Offline call-to-def compatibility only; never imports project code."""
from static_J import files,FUN
from bench import *
import ast,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
CACHE=Path(os.environ.get('PREFX_CACHE','snapshots'))
SPECS=json.loads(Path('static_manifest.json').read_text())
CHECK=json.loads(Path('source_digests.json').read_text())
def call_shapes(issue):
 # Parse isolated expressions only as syntax trees. Ignore star expansions and no-keyword calls.
 out=set()
 for m in re.finditer(r'(?<!\w)([A-Za-z_]\w*)[ \t]*\(',issue):
  nm=m[1]
  if keyword.iskeyword(nm) or re.search(r'(?:def|class)\s*$',issue[max(0,m.start()-20):m.start()]):continue
  text=issue[m.start():m.start()+1200];depth=0
  for j,t in enumerate(text):
   if t=='(':depth+=1
   elif t==')':
    depth-=1
    if not depth:break
  if depth:continue
  try:node=ast.parse(text[:j+1],mode='eval').body
  except (SyntaxError,ValueError,RecursionError):continue
  if not isinstance(node,ast.Call) or not node.keywords or any(isinstance(a,ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):continue
  out.add((nm,len(node.args),tuple(sorted(k.arg for k in node.keywords))))
 return sorted(out)
def located(source):
 db=defaultdict(list);tree=ast.parse(source)
 def traverse(n,p=()):
  for t in ast.iter_child_nodes(n):
   if isinstance(t,FUN):
    name='.'.join((*p,t.name));db[name].append(t);traverse(t,(*p,t.name))
   elif isinstance(t,ast.ClassDef):traverse(t,(*p,t.name))
   else:traverse(t,p)
 traverse(tree)
 return db
def contract(f):
 a=f.args
 pos=[t.arg for t in [*a.posonlyargs,*a.args]]
 req=set(pos[:len(pos)-len(a.defaults)])
 if pos and pos[0] in ('self','cls'):req.discard(pos[0]);pos=pos[1:]
 kw={t.arg for t in [*a.args,*a.kwonlyargs]}-{'self','cls'}
 req.update(q.arg for q,d in zip(a.kwonlyargs,a.kw_defaults) if d is None)
 return pos,kw,req,a.vararg is not None,a.kwarg is not None
def compatible(spec,npos,names):
 pos,kw,must,var,anykw=spec
 if npos>len(pos) and not var:return False
 provided=set(pos[:npos])
 return not provided&names and (anykw or names<=kw) and must<=provided|names and bool(names&kw)
def evidence(qname,node,shapes,body):
 nm=qname.rsplit('.',1)[-1];owner=qname.split('.')[-2] if '.' in qname else ''
 aliases={nm}
 if nm in ('__init__','__new__') and owner:aliases.add(owner)
 spec=contract(node);all_names={t for n,k,ks in shapes for t in ks};counts=[0]*7
 for name,npos,q in shapes:
  names=set(q);match=name in aliases;bind=compatible(spec,npos,names)
  counts[0]+=int(match and bind)
  counts[1]+=int(match and bool(names&spec[1]))
  counts[2]+=int(match and bool(names&body))
  counts[3]+=int(match)
  counts[4]+=int(bind)
  counts[5]+=int(match and bool(all_names&spec[1]))
  counts[6]+=len(names&body)
 return counts
def extract(x):
 spec=SPECS[x.iid];assert spec[2]==x.p['snapshot_id']
 shapes=call_shapes(x.p['issue']);stats={'shapes':len(shapes),'files':0,'definitions':0,'parse_errors':0}
 if not shapes:return {},stats
 assert filehash(CACHE/(x.iid+'.tgz'))==CHECK[x.iid]
 by=defaultdict(list)
 for k in x.by:
  if k in x.seen or not k[0].endswith('.py'):continue
  by[k[0]].append(k)
 feats={}
 for path,source in files(x.iid,spec[1],set(by),CACHE):
  stats['files']+=1
  try:db=located(source)
  except (UnicodeError,RecursionError,SyntaxError,ValueError):stats['parse_errors']+=1;continue
  lines=source.decode('utf8','replace').splitlines()
  for k in by[path]:
   rows=x.lib[x.rank[k]]['source_lines']
   fns=[fn for fn in db.get(k[1],[]) if any(fn.lineno<=a<=fn.end_lineno for a in rows)]
   if len(fns)!=1:continue
   stats['definitions']+=1;fn=fns[0]
   tags=set(RX.findall('\n'.join(lines[fn.lineno-1:fn.end_lineno])))
   v=evidence(k[1],fn,shapes,tags)
   if any(v):feats[k]=v
 return feats,stats
