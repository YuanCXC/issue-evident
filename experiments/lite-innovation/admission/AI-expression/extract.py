"""Pre-fix AST alignment only. No benchmark target, no upstream imports, only numeric projections written."""
from common import *
import ast,tarfile,warnings,tokenize,io
warnings.filterwarnings('ignore',category=SyntaxWarning)
warnings.filterwarnings('ignore',category=DeprecationWarning)
PRE=Path(os.environ.get('PREFX_CACHE','snapshots'))
M=json.loads(Path('snapshots.json').read_text());assert M.keys()==SCOPE
F=(ast.FunctionDef,ast.AsyncFunctionDef)
OPS={ast.Eq:'==',ast.NotEq:'!=',ast.Lt:'<',ast.LtE:'<=',ast.Gt:'>',ast.GtE:'>=',ast.Add:'+',ast.Sub:'-',ast.Mult:'*',ast.Div:'/',ast.FloorDiv:'//',ast.Pow:'**',ast.Mod:'%',ast.BitOr:'|',ast.BitAnd:'&',ast.LShift:'<<',ast.RShift:'>>',ast.BitXor:'^',ast.MatMult:'@'}
def safe(p):
 return p.endswith('.py') and not re.search(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)',p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def files(i,p,required):
 commit,snap,H=M[kh(i)];assert snap==p['snapshot_id']
 q=PRE/(i+'.tgz');assert filehash(q)==H
 done=set()
 with tarfile.open(q,'r:gz') as z:
  for member in z:
   root,_,path=member.name.partition('/')
   if path not in required or not member.isfile() or member.size>3000000:continue
   assert safe(path) and root.endswith('-'+commit) and path not in done and not path.startswith('/') and '..' not in path.split('/')
   done.add(path);yield path,z.extractfile(member).read()
   if done==required:break
def all_functions(src):
 db=defaultdict(list)
 def visit(node,key=()):
  if isinstance(node,(*F,ast.ClassDef)):
   key=(*key,node.name)
   if isinstance(node,F):db['.'.join(key)].append(node)
  for sub in ast.iter_child_nodes(node):visit(sub,key)
 visit(ast.parse(src));return db
def skeleton(node,atoms=None):
 op=type(node)
 if isinstance(node,(ast.cmpop,ast.operator,ast.boolop,ast.unaryop)):
  if atoms is not None:atoms.append(('op',OPS.get(op,op.__name__)))
  return ('op',)
 tag=op.__name__
 if isinstance(node,ast.Constant):
  tag+=':'+type(node.value).__name__
  if atoms is not None:
   if type(node.value) in (str,int,float) and len(str(node.value))<=80:atoms.append(('literal',str(node.value)))
   else:atoms.append(('other',''))
 elif atoms is not None:
  if isinstance(node,ast.Name):atoms.append(('identifier',node.id))
  if isinstance(node,ast.Attribute):atoms.append(('member',node.attr))
  if isinstance(node,ast.keyword):atoms.append(('keyword',node.arg or ''))
 return (tag,*(skeleton(c,atoms) for c in ast.iter_child_nodes(node)))
def locations(n):
 for k in ast.iter_child_nodes(n):
  if isinstance(k,(*F,ast.ClassDef,ast.Lambda)):continue
  yield k;yield from locations(k)
def signatures(fn,visible):
 body=fn.body
 if body and isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant) and isinstance(body[0].value.value,str):body=body[1:]
 docless=[n for n in locations(fn) if isinstance(n,(ast.Return,ast.Assign,ast.AnnAssign,ast.AugAssign,ast.If,ast.While,ast.Raise,ast.Assert,ast.Expr))]
 out=[]
 for order,n in enumerate(docless):
  if isinstance(n,(ast.If,ast.While,ast.Assert)):expr=n.test
  elif isinstance(n,ast.Raise):expr=n.exc
  else:expr=n.value
  if not isinstance(expr,(ast.Call,ast.BinOp,ast.BoolOp,ast.Compare,ast.UnaryOp,ast.Subscript,ast.Attribute,ast.IfExp)):continue
  if not all(a in visible for a in range(expr.lineno,expr.end_lineno+1)):continue
  atoms=[];shape=skeleton(expr,atoms)
  if 2<=len(atoms)<=24:out.append(((type(n).__name__,shape),order,tuple(atoms)))
 if not out:return []
 # Match the executable-body skeleton; function names, signature, comments and docstrings are not scores.
 form=tuple(skeleton(t) for t in body) if not any(isinstance(n,(*F,ast.ClassDef,ast.Lambda)) for stmt in body for n in ast.walk(stmt)) else None
 return [(shape,order,a,form) for shape,order,a in out]
def meaningful(a):
 role,s=a
 return (role in ('identifier','member','keyword') and len(s)>1 and s not in ('self','cls','args','kwargs','None','True','False')) or (role=='literal' and len(s)>=2 and any(c.isalnum() for c in s))
def explicit(a,query,words0,ops):
 role,s=a
 if role=='op':return s in ops
 if not meaningful(a):return False
 if role=='literal':return s in query
 return s in words0
def pair_data(ref,other,query):
 query0=set(re.findall(r'[A-Za-z_]\w*',query,re.ASCII));ops=set(re.findall(r'(?<![-+/*=|<>&^%!?])(?:==|!=|<=|>=|\*\*|//|<<|>>|[-+/*<>&^%|@])(?![-+/*=|<>&^%!?])',query))
 anchors=defaultdict(list)
 for idx,v in ref.items():
  for shape,ordinal,atoms,full in v:anchors[shape].append((idx,ordinal,atoms,full))
 pairs=defaultdict(list)
 for j,v in other.items():
  for shape,order,b,f in v:
   for aidx,k,a,g in anchors.get(shape,()):
    if len(a)!=len(b):continue
    shared={s for s,t in zip(a,b) if s==t and meaningful(s)}
    if not shared:continue
    left={s for s,t in zip(a,b) if s!=t}-set(b)
    right={t for s,t in zip(a,b) if s!=t}-set(a)
    if not left or not right:continue
    ck=lambda q:sum(explicit(t,query,query0,ops) for t in q)
    forward=ck(right);reverse=ck(left);unlocalized=ck(set(b))
    pairs[j].append((int(f is not None and f==g and k==order),aidx,len(shared),sum(s!=t for s,t in zip(a,b)),forward,reverse,unlocalized))
 return pairs
def one(d,i):
 m=d.m;p=d.packet(i);lib=p['lib'];base=set(p['base']);t=p['table']
 options=[n for n in range(len(t)) if not locked(p,n)]
 out=dict(id=kh(i),n=len(t),hash=p['sha'],tokens=p['estimate'])
 if not options:return dict(out,slot=None,candidates=[],stats={})
 slot=max(options,key=lambda n:(*scalar(render(lib[t[n]],n),m),n))
 cap=scalar(render(lib[t[slot]],slot),m)
 nf=len(p['fallback']);B=len(p['bound']);assert set(map(tuple,p['bound']))==set(p['keys'][:B])
 by=defaultdict(list);anchors=set(t[:nf]);roles={j:a for a,j in enumerate(t[:nf])}
 for j in [*t[:nf],*range(B)]:
  k=p['keys'][j]
  if not safe(k[0]) or (j not in anchors and k in base):continue
  by[k[0]].append(j)
 refs={};proposals={};stats=Counter();geo=defaultdict(list)
 for k in p['base'][:10]:
  if k in p['keys'][:B]:
   j=p['keys'][:B].index(k);v=lib[j]['source_lines']
   if v:geo[k[0]].append((min(v),max(v)))
 for path,b in files(i,p,set(by)):
  stats['files']+=1
  try:
   text=b.decode('utf-8');code=text.splitlines()
   if any(c in text for c in ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")):continue
   db=all_functions(text)
  except (SyntaxError,UnicodeError,ValueError,RecursionError):continue
  for j in sorted(set(by[path])):
   card=lib[j];qname=card['key'][1];src=lines(card)
   if not src or not all(0<n<=len(code) and code[n-1]==line for n,line in src):continue
   nums={n for n,_ in src}
   funcs=[n for n in db.get(qname,()) if any(n.lineno<=l<=n.end_lineno for l in nums)]
   if len(funcs)!=1:continue
   stats['resolved']+=1
   v=signatures(funcs[0],nums)
   if j in anchors:refs[roles[j]]=v
   else:proposals[j]=v
 pairs=pair_data(refs,proposals,p['issue'])
 stats.update(dict(refs=len(refs),unshown=len(proposals),sites=sum(bool(v) for v in proposals.values()),paired=len(pairs)))
 for mode in ('body','site'):
  ok=[j for j,records in pairs.items() if any((h[0] or mode=='site') and h[4]>0 and h[5]==0 for h in records)]
  stats[mode+'_directed_before_budget']=len(ok)
 primary=[]
 if stats['site_directed_before_budget']:
  weights=dictionary(p,archived(p));names={k[1].split('.')[-1] for k in p['base'][:nf]}
  for j in sorted(proposals):
   cd=lib[j];key=p['keys'][j]
   if len(cd['source_lines'])>cap[0]:continue
   c=render(cd,slot);cost=scalar(c,m)
   if not fits(cost,cap):continue
   lo,hi=min(c['lines']),max(c['lines'])
   near=min((abs(lo-a) for a,z in geo[key[0]]),default=10**7)
   inter=min((max(0,lo-z,a-hi) for a,z in geo[key[0]]),default=10**7)
   lex=sum(weights[w] for w in shown(c)&weights.keys())
   primary.append([j,near,inter,lex,int(key[1].split('.')[-1] in names),pairs.get(j,[])])
 return dict(out,slot=slot,caps=cap,candidates=primary,stats=dict(stats))
def load_parts():
 rows=[]
 for path in sorted(Path('results').glob('part-*.jl')):rows.extend(map(json.loads,path.read_text().splitlines()))
 rows.sort(key=lambda x:x['id']);assert len(rows)==177 and {r['id'] for r in rows}==SCOPE
 return rows
def census(rows):
 out={'n':len(rows),'donor':sum(r['slot'] is not None for r in rows),'stats':{}}
 for mode in ('body','site'):
  c=Counter()
  for r in rows:
   c['before_budget']+=r['stats'].get(mode+'_directed_before_budget',0)
   c['raw_cases']+=int(r['stats'].get(mode+'_directed_before_budget',0)>0)
   P={u[0]:[p for p in u[-1] if p[0] or mode=='site'] for u in r['candidates']}
   signed={j for j,recs in P.items() if any(rec[4]>0 and rec[5]==0 for rec in recs)};peers={j for j,recs in P.items() if recs}
   c['supported']+=len(signed);c['supported_cases']+=int(bool(signed))
   c['multiple_unshown']+=int(bool(signed) and len(P)>=2)
   c['disambiguating_cases']+=int(bool(signed) and len(peers)>=2)
   c['multiple_signed_cases']+=int(len(signed)>=2)
  out['stats'][mode]=dict(c)
 return out
def run(n,part):
 verify_files();check_file('extract.sha256')
 d=Reader();rows=[];start=time.time()
 f=Path('results/part-'+str(part)+'.jl')
 with f.open('w') as fp:
  for ix,i in enumerate(sorted(d.ref)):
   if ix%n!=part:continue
   x=one(d,i);rows.append(x);fp.write(compact(x)+'\n');fp.flush()
   if len(rows)%10==0:print(len(rows),round(time.time()-start,1),flush=True)
 print(census(rows),flush=True)
def seal():
 rows=load_parts();counts=census(rows)
 path=Path('results/support.jl');path.write_text(''.join(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n' for x in rows))
 counts['digest']=filehash(path);Path('results/census.json').write_text(json.dumps(counts,sort_keys=True,indent=1)+'\n')
 print(counts)
if __name__=='__main__':
 if sys.argv[1]=='seal':seal()
 else:run(int(sys.argv[1]),int(sys.argv[2]))
