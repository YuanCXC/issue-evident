"""Map exact pre-change identifiers to sharing incidence only, no source code exported."""
from base import *
from observe import *
import ast,tarfile,tokenize,io,re,gzip,sys,warnings
from concurrent.futures import ProcessPoolExecutor
warnings.filterwarnings('ignore',category=SyntaxWarning)
def getdocs(i,root,cohort,paths):
 z=Path(root)/(i+'.tgz')
 assert re.fullmatch(r'[\w.-]+',i) and z.stat().st_size<80000000 and sha(z)==cohort['archive']
 docs={};paths=set(paths)
 with tarfile.open(z,'r:gz') as f:
  for m in f:
   name,_,path=m.name.partition('/')
   assert name==cohort['repo'].split('/')[-1]+'-'+cohort['commit']
   if path not in paths:continue
   assert not path.startswith('/') and '..'not in path.split('/') and path.endswith('.py')
   assert m.isfile()and not m.islnk()and not m.issym()and m.size<=4000000
   b=f.extractfile(m).read();paths.remove(path)
   try:
    s=b.decode(tokenize.detect_encoding(io.BytesIO(b).readline)[0]);docs[path]=(s.splitlines(),ast.parse(s))
   except (LookupError,RecursionError,SyntaxError,UnicodeError,ValueError):pass
   if not paths:break
 return docs
import base64,zlib
FUNC=(ast.FunctionDef,ast.AsyncFunctionDef)
def definitions(t):
 index=defaultdict(list)
 def visit(n,path,parents):
  if isinstance(n,FUNC+(ast.ClassDef,)):
   path=(*path,n.name)
   if isinstance(n,FUNC):index['.'.join(path)].append((n,parents))
   parents=(*parents,n)
  for child in ast.iter_child_nodes(n):visit(child,path,parents)
 visit(t,(),())
 imp=defaultdict(list)
 for a in t.body:
  if isinstance(a,(ast.Import,ast.ImportFrom)):
   for s in a.names:
    name=s.asname or s.name.split('.')[0]
    if name!='*':imp[name].append(a)
 return index,imp
def start(n):return min([n.lineno,*[u.lineno for u in n.decorator_list]])
def lineinfo(path,name,doc,idx,v):
 if path not in doc or len(idx[path][0].get(name,[]))!=1:
  u={(path,n)for n in v['source_lines']}
  assert u
  return u,u,False
 src,t=doc[path];maps,imp=idx[path];fn,pa=maps[name][0]
 def lines(a,b):return {(path,n)for n in range(a,b+1)if src[n-1].strip()}
 own=lines(start(fn),fn.end_lineno);rich=own.copy()
 for o in pa:
  q=o.body[0];first=start(q)if isinstance(q,FUNC+(ast.ClassDef,))else q.lineno
  rich|=lines(start(o),max(first-1,o.lineno))
 names={u.id for u in ast.walk(fn)if isinstance(u,ast.Name)and isinstance(u.ctx,ast.Load)}
 for a in names:
  for stmt in imp.get(a,[]):rich|=lines(stmt.lineno,stmt.end_lineno)
 assert 0<len(own)<=len(rich)
 return own,rich,True
def incidence(items):
 rows=defaultdict(int)
 for j,s in enumerate(items):
  for k in s:rows[k]|=1<<j
 return sorted(Counter(rows.values()).items())
def extract(t):
 r,c,m,packets,source=t;i=r['iid']
 b=(packets/(i+'.json.gz')).read_bytes();assert digest(b)==m[0]
 p=json.loads(gzip.decompress(b));assert p['iid']==i and c['snapshot_id']==p['snapshot_id']==m[3]
 K=m[1];U=K+[j for j in range(len(p['bound']))if j not in K];lib=p['library']
 assert digest(dump([digest(dump([i,*lib[j]['key']]).encode())for j in K]).encode())==m[4]
 used=set(r['D'])|set(r['T21']);paths={lib[U[j]]['key'][0]for j in used}
 docs=getdocs(i,source,c,paths);idx={path:definitions(a)for path,(v,a)in docs.items()}
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'];Q=terms(issue);qt=split(issue)
 top=split(issue.splitlines()[0]);rows={};values={}
 for j in sorted(used):
  v=lib[U[j]];f,g=v['key'];small,big,exact=lineinfo(f,g,docs,idx,v)
  rows[j]=(small,big,exact)
  a,b,nom=r['pos'][j]if j<len(K)else(99,99,0)
  pos=r['D'].index(j)if j in r['D']else 50
  text=g+' '+'\n'.join(re.findall(r'^\d+: (.*)$',v['text'],re.M));s=split(text);name=g.split('.')[-1].lower().strip('_')
  x=[1/(1+pos),max(0.,1-pos/10),float(pos==0),float(pos<3),1/a,1/b,a<=10,b<=10,nom,max(0.,1-j/len(K)),
     scale(len(qt&split(g))),name in Q,scale(len(qt&split(f))),scale(len(top&s)),scale(len(qt&s)/3),scale(len(terms(text)&Q)/3),
     scale(len(small)/30),scale(len(big)/30)]
  values[j]=[unit(u)for u in x]
 out={k:r[k]for k in ('iid','repo','audit','transfer','D','T21')}
 for mode in ('D','T21'):out[mode+'_x']=[values[j]for j in r[mode]]
 for k,name in [(0,'bare'),(1,'rich')]:
  out[name]=incidence([rows[j][k]for j in r['T21']])
 out['fallback']=sum(not rows[j][2]for j in r['T21'])
 out['fallback_D']=sum(not rows[j][2]for j in r['D'])
 return out
def build(packets,source,t23):
 assert sha('metadata.json')=='d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'
 assert sha('cohort.json')=='3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
 assert sha(t23)=='c1ea8e81de89f3e66ecf03eaa5b8b0e3eb485e5417a504d8ddebb2ba8563672e'
 T=json.loads(zlib.decompress(base64.b64decode(t23.read_bytes())))
 C=json.loads(Path('cohort.json').read_bytes());M=json.loads(Path('metadata.json').read_bytes());assert C.keys()==M.keys()=={r['iid']for r in T}
 with ProcessPoolExecutor(max_workers=3)as pool:
  q=list(pool.map(extract,[(r,C[r['iid']],M[r['iid']],packets,source)for r in T],chunksize=2))
 seal('numeric.z64',base64.b64encode(zlib.compress(dump(q).encode(),9)).decode()+'\n')
 print(len(q),sum(v['fallback']for v in q),sum(bool(v['fallback'])for v in q),sha('numeric.z64'))
if __name__=='__main__':build(*map(Path,sys.argv[1:4]))
