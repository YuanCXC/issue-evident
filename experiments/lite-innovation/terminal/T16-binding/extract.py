"""Read only frozen, pre-change, whitelisted Python files in tar members. Do not extract or execute project code."""
from base import *
from observe import *
import gzip,sys,tarfile,ast,tokenize,io,warnings
from concurrent.futures import ProcessPoolExecutor
warnings.filterwarnings('ignore',category=SyntaxWarning)
fn=(ast.FunctionDef,ast.AsyncFunctionDef)
skip=fn+(ast.ClassDef,ast.Lambda)
def findnames(source):
 t=source.decode(tokenize.detect_encoding(io.BytesIO(source).readline)[0])
 vals=defaultdict(list)
 def visit(u,prefix=''):
  for n in ast.iter_child_nodes(u):
   if isinstance(n,skip[:-1]):
    name=prefix+n.name
    if isinstance(n,fn):vals[name].append(n)
    visit(n,name+'.')
   else:visit(n,prefix)
 visit(ast.parse(t));return vals
def tree(n):
 if n is None or isinstance(n,skip):return
 yield n
 for c in ast.iter_child_nodes(n):yield from tree(c)
def symbol(n):
 if isinstance(n,ast.Name):return n.id
 if isinstance(n,ast.Attribute):return n.attr
 if isinstance(n,ast.keyword):return n.arg or ''
 return ''
def triple(t):
 w=re.findall('[a-zA-Z_]+',t.lower());return {s for s in zip(w,w[1:],w[2:])if sum(map(len,s))>=12}
def marked(z):
 return {t for n in tree(z) for t in terms(symbol(n))}
def stacksource(s,path,q,fn):
 frames=re.findall(r'File\s+["\x27]([^"\x27]+)["\x27],\s*line\s+(\d+),\s*in\s+(\w+)',s)
 def eq(f):
  f=f.replace(chr(92),'/');return f==path or f.endswith('/'+path)
 mystack=[(k,int(line))for k,(f,line,name)in enumerate(frames)if eq(f) and name==q.split('.')[-1]]
 return [bool(mystack),bool(mystack and mystack[-1][0]==len(frames)-1),any(fn.lineno<=line<=fn.end_lineno for k,line in mystack)]
def fields(f,q,g,S):
 issue,Q,U,T,E=S
 nodes=[z for k in g.body for z in tree(k)if not (isinstance(k,ast.Expr)and isinstance(k.value,ast.Constant)and isinstance(k.value.value,str))]
 source={x for z in nodes for x in terms(symbol(z))}
 exc={symbol(z)for z in nodes} & E
 lit={t for n in nodes if isinstance(n,ast.Constant)and isinstance(n.value,str)for t in triple(n.value)}&T
 parameters=set(terms(' '.join(z.arg for z in g.args.args+g.args.posonlyargs+g.args.kwonlyargs)))
 A=parameters&Q;cw=parameters&U
 G=[];R=[];emitting=set();msg=set();leaf=set();guard=set();bindings=[];out=[]
 def event(n):
  return isinstance(n,(ast.Raise,ast.Return,ast.Yield,ast.YieldFrom,ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Delete,ast.Assert))or isinstance(n,ast.Call)and symbol(n.func)=='warn'
 for n in nodes:
  if isinstance(n,(ast.If,ast.While,ast.IfExp)):
   m=marked(n.test);G.append((n,m));guard|=m
  if event(n):
   ids=marked(n);R.append((n,ids));leaf|=ids
  if isinstance(n,ast.Raise) or isinstance(n,ast.Call)and symbol(n.func)=='warn':
   t=n.exc if isinstance(n,ast.Raise)else n
   emitting|={symbol(z)for z in tree(t)}&E
   msg|={a for z in tree(t) if isinstance(z,ast.Constant)and isinstance(z.value,str)for a in triple(z.value)}&T
 base=stacksource(issue,f,q,g)+[scale(len(source&Q)/4),scale(len(source&U)),scale(len(A)),scale(len(cw)),scale(len(exc)),scale(len(lit)),scale(len(nodes)/80),scale(len(parameters)/4)]
 role=[scale(len(leaf&Q)/2),scale(len(guard&Q)/2),scale(len(leaf&U)),scale(len(guard&U)),scale(len(guard&A)),scale(len(leaf&A)),scale(len(emitting)),scale(len(msg)),scale(len(G)/3),scale(len(R)/5)]
 def summarize(pairs):
  features=[]
  for n,a,t,b in pairs:
   out=isinstance(t,(ast.Return,ast.Raise,ast.Yield,ast.YieldFrom))
   features.append([bool(a&Q),bool(a&A),bool(a&U),bool((a&Q) and (b&Q)),bool((a&Q) and ((b-a)&Q)),bool(a&b&Q),bool(a&Q and out),bool(a&A and out)])
  return [scale(sum(x[j] for x in features))for j in range(8)]
 for n,a in G:
  # AST containment is a syntactic control proxy only. Exclude events in the guard expression.
  cand=[(t,b)for t,b in R if t.lineno>=n.test.end_lineno]
  later=next(((t,b)for t,b in cand if t.lineno>n.lineno),None)
  if later:out.append((n,a,*later))
  for t,b in cand:
   if t.lineno<=n.end_lineno and (t.lineno>n.test.end_lineno or t.col_offset>=n.test.end_col_offset):bindings.append((n,a,t,b))
 return [unit(x)for x in base+role+summarize(bindings)+summarize(out)]
def sample(payload):
 r,m,c,A,B=payload;i=r['iid'];tmp=Path(B)/(i+'.tgz')
 assert re.fullmatch(r'[\w.-]+',i) and tmp.stat().st_size<80000000 and sha(tmp)==c['archive']
 b=(Path(A)/(i+'.json.gz')).read_bytes();assert digest(b)==m[0]
 p=json.loads(gzip.decompress(b));assert p['snapshot_id']==c['snapshot_id']==m[3]and p['iid']==i
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 U=terms(' '.join(re.findall(r'\b([A-Za-z_]\w*)\s*=(?!=)',issue)))
 E=set(re.findall(r'\b(?:[A-Z]\w*(?:Error|Warning|Exception)|Exception|StopIteration)\b',issue))
 S=(issue,terms(issue),U,triple(issue),E)
 k=m[1];seq=k+[j for j in range(len(p['bound'])) if j not in k];want=defaultdict(list)
 X={t:None for t in r['value']}
 for t in r['value']:
  u=p['library'][seq[int(t)]];path,q=u['key']
  assert path.endswith('.py') and '..' not in path.split('/')and not path.startswith('/')
  want[path].append((t,q,u['source_lines']))
 with tarfile.open(tmp,'r:gz') as f:
  for member in f:
   root,_,name=member.name.partition('/');assert root==c['repo'].split('/')[-1]+'-'+c['commit']
   if name not in want:continue
   assert member.isfile() and not member.islnk()and not member.issym()and member.size<=4000000
   raw=f.extractfile(member).read()
   try:db=findnames(raw)
   except (SyntaxError,ValueError,UnicodeError,LookupError,RecursionError):db={}
   for t,q,source_lines in want.pop(name):
    opts=[u for u in db.get(q,())if min([u.lineno]+[a.lineno for a in u.decorator_list])<=max(source_lines)and min(source_lines)<=u.end_lineno]
    if len(opts)==1:X[t]=fields(name,q,opts[0],S)
   if not want:break
 return dict(iid=i,X=X)
def main(A,B):
 meta=json.loads(Path('metadata.json').read_bytes());cohort=json.loads(Path('cohort.json').read_bytes())
 D=rows('input15.jsonl');assert len(D)==263 and meta.keys()==cohort.keys()and sha('input15.jsonl')=='cfefb08abed17e952e4fead0033ee92bb6c2e215a0e05f6b6e021807d232c0f9'
 with ProcessPoolExecutor(3)as ex:
  V=list(ex.map(sample,[(r,meta[r['iid']],cohort[r['iid']],A,B)for r in D]))
 print('verified',sum(x is not None for r in V for x in r['X'].values()),'/',sum(len(r['X'])for r in V),flush=True)
 assert all(x is None or len(x)==37 for r in V for x in r['X'].values())
 seal('fields.jsonl',''.join(dump(v)+'\n'for v in V))
if __name__=='__main__':main(*sys.argv[1:])
