"""Read only pre-fix .py members as data. No extraction, imports or target execution."""
from policy import *
import ast,tarfile,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
FUN=(ast.FunctionDef,ast.AsyncFunctionDef)
def own(node):
 for kid in ast.iter_child_nodes(node):
  if isinstance(kid,(*FUN,ast.ClassDef,ast.Lambda)):continue
  yield kid;yield from own(kid)
def attr(n):
 return isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id in ('self','cls')
def events(node):
 defs=defaultdict(set);uses=set()
 for n in own(node):
  if attr(n) and isinstance(n.ctx,ast.Store):defs[n.attr].add(n.lineno)
  expr=None
  if isinstance(n,(ast.Return,ast.Yield,ast.YieldFrom)):expr=n.value
  if isinstance(n,(ast.If,ast.While,ast.IfExp,ast.Assert)):expr=n.test
  if isinstance(n,ast.Raise):expr=n.exc
  if expr is not None:
   uses.update(z.attr for z in (expr,*own(expr)) if attr(z) and isinstance(z.ctx,ast.Load))
 return defs,uses
def parse(src):
 root=ast.parse(src);db=defaultdict(list);writers=defaultdict(lambda:defaultdict(set));decl=set()
 def walk(n,p=(),owner=None):
  for t in ast.iter_child_nodes(n):
   if isinstance(t,FUN):
    name='.'.join((*p,t.name));w,r=events(t) if owner else ({},set())
    if owner:
     for field in w:writers[owner][field].add((name,t.lineno))
    db[name].append((t.lineno,t.end_lineno,owner,w,r));decl.add(t.lineno)
    walk(t,(*p,t.name),None)
   elif isinstance(t,ast.ClassDef):walk(t,(*p,t.name),(*p,t.name))
   else:walk(t,p,owner)
 walk(root)
 return db,writers,{v:i for i,v in enumerate(sorted(decl))}
def files(iid,expected,paths,cache):
 seen=set();target=cache/(iid+'.tgz')
 if not paths:return
 assert target.is_file(),str(target)
 with tarfile.open(target,'r:gz') as tf:
  for m in tf:
   if not m.isfile():continue
   head,_,f=m.name.partition('/')
   if f not in paths:continue
   assert head.endswith('-'+expected) and f.endswith('.py') and not f.startswith('/') and '..' not in f.split('/') and f not in seen and m.size<10**7
   seen.add(f);yield f,tf.extractfile(m).read()
   if seen==paths:break
 assert seen==paths,(iid,paths-seen)
def prepare(x,keys,spec,cache):
 repo,hashval,snapshot=spec
 assert x.p['snapshot_id']==snapshot
 focus=x.base[:10]
 paths={k[0] for k in keys}&{t[0] for t in focus}
 numeric={};manifest={};stats=Counter()
 for path,src in files(x.iid,hashval,paths,cache):
  manifest[path]=hashlib.sha256(src).hexdigest();stats['files']+=1
  try:db,writers,ordr=parse(src)
  except (SyntaxError,UnicodeError,RecursionError):stats['parse_error']+=1;continue
  def find(k):
   if k not in x.rank:return None
   lineset=x.lib[x.rank[k]]['source_lines']
   nodes=[node for node in db.get(k[1],[]) if any(node[0]<=n<=node[1] for n in lineset)]
   return nodes[0] if len(nodes)==1 else None
  nodes={k:find(k) for k in list(keys)+x.base if k[0]==path}
  available=defaultdict(set)
  for t in x.base:
   tnode=nodes.get(t)
   if tnode and tnode[2]:available[tnode[2]].update(tnode[3])
  for k in keys:
   if k[0]!=path:continue
   stats['options']+=1
   if not nodes[k]:continue
   stats['resolved_options']+=1
   j,card,ts=x.feasible(k);lo,hi,owner,assign,uses=nodes[k]
   visible={f for f,ls in assign.items() if ls & set(card['lines'])}
   exact=no_unique=no_visible=no_bind=0;geo=[10**7]*4
   for t in focus:
    if t not in nodes or not nodes[t]:continue
    a,b,par,w,r=nodes[t]
    dis=(abs(lo-a),abs(lo+hi-a-b)/2,max(0,lo-b,a-hi),abs(ordr[lo]-ordr[a]))
    geo=[min(v,z) for v,z in zip(geo,dis)]
    if owner is None or owner!=par:continue
    need=r-available[owner];match=set(assign)&need
    singleton={field for field in assign if len(writers[owner][field])==1}
    exact+=len(visible&match&singleton);no_unique+=len(visible&match)
    no_visible+=len(match&singleton);no_bind+=min(len(need),len(visible&singleton))
   numeric[str(x.rank[k])]=[exact,no_unique,no_visible,no_bind,*geo]
 return {'features':numeric,'counts':dict(stats),'hash':digest(compact(sorted(manifest.items())))}
def main():
 cache=Path(os.environ.get('PREFX_CACHE','snapshots'))
 manifest=json.loads(Path('static_manifest.json').read_text());d=Data();out={};stats=Counter();t=time.time()
 for ii,(iid,spec) in enumerate(sorted(manifest.items())):
  assert iid not in SKIP and not is_prior(iid)
  x=Context(d,iid);profile,scores=geometry(x);assert len(profile)>=2
  row=prepare(x,profile,spec,cache)
  out[iid]=row;stats.update(row['counts'])
  if ii%20==0:print('files indexed',ii+1,round(time.time()-t,1),dict(stats),flush=True)
 assert len(out)==189
 print('complete',dict(stats))
 Path('features_J.json').write_text(compact(out)+'\n')
if __name__=='__main__':main()
