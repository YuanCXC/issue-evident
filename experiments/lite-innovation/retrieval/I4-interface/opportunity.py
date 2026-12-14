"""Untargeted interface inventory; no import, evaluation or execution of target code."""
from ledger import *
import warnings,tarfile,ast,itertools
warnings.filterwarnings('ignore',category=SyntaxWarning)
def fixed():
 for row in Path('lock.sha256').read_text().splitlines():
  h,p=row.split();assert sha(Path(p).read_bytes())==h
def digest(k):return sha(json.dumps(k,separators=(',',':')).encode())
def declarations(b):
 s=b.decode('utf8','replace')
 if 'class' not in s or any(x in s for x in ('\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029')):return {}
 try:t=ast.parse(s)
 except (SyntaxError,ValueError,RecursionError):return {}
 types=Counter(n.name for n in t.body if isinstance(n,ast.ClassDef));lines=s.splitlines();v={}
 for n in t.body:
  if not isinstance(n,ast.ClassDef) or n.keywords or types[n.name]!=1:continue
  if n.bases and not (len(n.bases)==1 and isinstance(n.bases[0],ast.Name) and n.bases[0].id=='object'):continue
  fs=[y for y in n.body if isinstance(y,(ast.FunctionDef,ast.AsyncFunctionDef))];unique=Counter(y.name for y in fs);z={}
  for y in fs:
   if unique[y.name]!=1:continue
   start=y.lineno;end=min(start+7,y.end_lineno);ns=tuple(i for i in range(start,end+1) if lines[i-1].strip())
   z[y.name]=(len(ns),'\n'.join(f'{i}: {lines[i-1]}' for i in ns))
  if z:v[n.name]=z
 return v
cache={}
def source(A,r):
 D={};total=0
 if len(cache)>6500:cache.clear()
 with tarfile.open(A/(r['iid']+'.tgz'),'r:gz') as a:
  for o in a:
   top,_,p=o.name.partition('/');assert top.endswith('-'+r['commit']) and not p.startswith('/') and '..' not in p.split('/')
   if not o.isfile() or o.size>3000000 or not safe(p):continue
   total+=o.size;assert total<=180000000
   b=a.extractfile(o).read();sig=hashlib.sha256(b).digest()
   if sig not in cache:cache[sig]=declarations(b)
   for name,d in cache[sig].items():D[p,name]=d
 return D
def inventory(D,B):
 owners=defaultdict(set);out=defaultdict(set)
 for c,methods in D.items():
  for m in methods:owners[m].add(c)
 for (p,c),methods in D.items():
  anchors=sorted(m for m in methods if (p,c+'.'+m) in B and not (m.startswith('__') and m.endswith('__')))
  for m in methods:
   k=p,c+'.'+m
   if k in B:continue
   out['eligible'].add(k)
   if len(anchors)<2:continue
   out['receiver'].add(k);group=owners[m]-{(p,c)}
   if not group:continue
   out['frequency'].add(k)
   pairs=[group&owners[a] for a in anchors];pairs=[s for s in pairs if s]
   if not pairs:continue
   out['shared_name'].add(k)
   if sum(len(v)>=2 for v in pairs)>=2:out['minus'].add(k)
   if len(pairs)<2:continue
   peak=max(len(x&y) for x,y in itertools.combinations(pairs,2))
   if peak>=1:out['one_triad'].add(k)
   if peak>=2:out['full'].add(k)
 return out
levels='eligible receiver frequency shared_name minus one_triad full fit'.split()
def run(R,A,P,T,n,j):
 from tokenizers import Tokenizer
 fixed();assert sha(T.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
 meter=Tokenizer.from_file(str(T))
 C=load(A/'cases.jl');assert C.keys()==load(R/'cross.jl').keys() and len(C)==263
 target=Path(f'stage-{j}.jl');complete=load(target) if target.exists() else {}
 for a,i in enumerate(sorted(C)):
  if a%n!=j or i in complete:continue
  pkt=json.load(gzip.open(P/(i+'.json.gz')));assert pkt['iid']==i and pkt['snapshot_id']==C[i]['snapshot_id']
  B,by,protected,ref,slots=history(pkt);L=pkt['library'];assert all(len(by[tuple(L[r]['key'])])==1 for r in slots)
  D=source(A,{k:C[i][k] for k in ('iid','commit')});pool=inventory(D,B)
  for p,q in pool['full']:
   c,m=q.split('.');l,snip=D[p,c][m]
   for r in slots:
    card=L[r]
    if len(card['source_lines'])<l:continue
    text=f"{card['id']} {p}::{q}\n{snip}\n\n"
    if len(meter.encode(text,add_special_tokens=False).ids)<=card['tokens']:pool['fit'].add((p,q));break
  assert pool['fit']<=pool['full']<=pool['minus']<=pool['shared_name']<=pool['frequency']<=pool['receiver']<=pool['eligible']
  assert pool['full']<=pool['one_triad']<=pool['shared_name']
  v=dict(iid=i,snapshot_id=C[i]['snapshot_id'],classes=len(D),donors=len(slots),available={k:sorted(map(digest,pool[k])) for k in levels})
  with target.open('a') as f:f.write(json.dumps(v,sort_keys=True,separators=(',',':'))+'\n')
  print(a,len(D),len(pool['full']),len(pool['fit']),flush=True)
def seal(R):
 fixed();X={}
 for p in sorted(Path('.').glob('stage-*.jl')):
  for v in map(json.loads,p.open()):
   assert v['iid'] not in X;X[v['iid']]=v
 assert len(X)==263 and X.keys()==load(R/'cross.jl').keys()
 b=''.join(json.dumps(X[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(X)).encode()
 S=dict(digest=sha(b),n=len(X),classes=sum(v['classes'] for v in X.values()),donors=sum(v['donors'] for v in X.values()),levels={k:dict(cases=sum(bool(r['available'][k]) for r in X.values()),keys=sum(len(r['available'][k]) for r in X.values())) for k in levels})
 assert S['donors']==2194;Path('decisions.jl').write_bytes(b);Path('sealed.json').write_text(json.dumps(S,indent=2,sort_keys=True)+'\n');print(S)
if __name__=='__main__':
 if sys.argv[1]=='run':run(*map(Path,sys.argv[2:6]),*map(int,sys.argv[6:]))
 else:seal(Path(sys.argv[2]))
