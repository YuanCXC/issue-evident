"""Public pre-fix Python snapshots as data only. Never evaluate example text or target code."""
import ast,json,sys,re,tarfile,hashlib,math,warnings,gzip
from collections import defaultdict,Counter
from pathlib import Path
from importlib.util import resolve_name
warnings.simplefilter('ignore',SyntaxWarning)
def load(path):return {x['iid']:x for x in map(json.loads,open(path))}
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
def reject(p):
 b=p.rsplit('/',1)[-1];return deny.search(p) or b.startswith(('test_','conftest')) or b.endswith('_test.py')
def module(p):
 s=(p[:-12] if p.endswith('/__init__.py') else p[:-3]).replace('/','.')
 return s[4:] if s.startswith(('lib.','src.')) else s
words=re.compile(r'[a-zA-Z0-9_]+')
stop=set('any sum code test result this and order import with the are not always have when will first for can that was from name should how into issue would data error but than line return def else function try self true false none value default raise same type all file has what one more use using example given other only class print else new'.split())
def content(w):return 3<=len(w)<=80 and not w.isnumeric() and w not in stop
def norm(s):return words.findall(s.lower())
slot=re.compile(r'\{[^{}\n]{0,80}\}|%(?:\([^)]+\))?[-+0# ]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]')
def pattern(text):
 if not (4<=len(text)<=600):return None
 pieces=tuple(tuple(norm(k)) for k in slot.split(text) if words.search(k))
 cs=frozenset(w for group in pieces for w in group if content(w))
 return (pieces,cs) if len(cs)>=2 else None
def aligns(parts,Q,pos):
 potential=set()
 for j,group in enumerate(parts):
  locs=pos.get(group[0],())
  s={t+len(group) for t in locs if Q[t:t+len(group)]==group and (j==0 or any((t-g) in potential for g in range(9)))}
  if not s:return False
  potential=s
 return bool(potential)
kv=re.compile(r"""(?<!\w)([A-Za-z_]\w{1,70})[ \t]*=[ \t]*('[^'\n]{0,72}'|"[^"\n]{0,72}"|-?\d+(?:\.\d+)?\b|True\b|False\b|None\b)""")
def codeval(n):
 if isinstance(n,ast.Constant) and type(n.value) in (bool,float,int,type(None),str):return repr(n.value)
 if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub) and isinstance(n.operand,ast.Constant) and type(n.operand.value) in (float,int):return repr(-n.operand.value)
 return None
def qkeys(q):
 out=set()
 for k,v in kv.findall(q):
  if v[0] in "\"'":normval=repr(v[1:-1])
  else:normval=v
  out.add((k,normval))
 return out
def dotted(n):
 a=[]
 while isinstance(n,ast.Attribute):a.append(n.attr);n=n.value
 return '.'.join([n.id]+list(reversed(a))) if isinstance(n,ast.Name) else ''
def analyse(s):
 counts=Counter(w for w in norm(s) if content(w));lits=set();imports=[];calls=set()
 try:root=ast.parse(s)
 except (ValueError,SyntaxError,RecursionError):return counts,lits,imports,calls
 ignore=set()
 for n in ast.walk(root):
  if isinstance(n,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
   if n.body and isinstance(n.body[0],ast.Expr):ignore.add(id(n.body[0].value))
  if isinstance(n,ast.JoinedStr):
   ignore.update(id(v) for v in n.values)
   raw=''.join(k.value if isinstance(k,ast.Constant) and isinstance(k.value,str) else '{}' for k in n.values)
  elif isinstance(n,ast.Constant) and isinstance(n.value,str) and id(n) not in ignore:raw=n.value
  else:raw=''
  if raw and (pat:=pattern(raw)):lits.add(pat)
  if isinstance(n,ast.ImportFrom):
   for a in n.names:
    if a.name!='*':imports.append((a.asname or a.name,n.level,n.module or '',a.name))
  if isinstance(n,ast.Import):
   for a in n.names:imports.append((a.asname or a.name,0,a.name,''))
  if isinstance(n,ast.Call) and n.keywords:
   m=dotted(n.func)
   for t in n.keywords:
    if t.arg:
     v=codeval(t.value);calls.add((m,t.arg,v))
 return counts,lits,imports,calls
cache={}
def files(path,r):
 output={};size=0
 with tarfile.open(path,'r:gz') as z:
  for f in z:
   top,_,p=f.name.partition('/');assert top.endswith('-'+r['commit']) and '..' not in p.split('/') and not p.startswith('/')
   if not f.isfile() or not p.endswith('.py') or reject(p) or f.size>3000000:continue
   size+=f.size;assert size<=180000000
   b=z.extractfile(f).read();h=hashlib.sha256(b).digest()
   if h not in cache:cache[h]=analyse(b.decode('utf8',errors='replace'))
   output[p]=cache[h]
 return output
def import_keys(p,imports,roots):
 package=module(p) if p.endswith('/__init__.py') else module(p).rpartition('.')[0]
 result=set()
 for key,level,m,s in imports:
  if level:
   try:m=resolve_name('.'*level+m,package)
   except ImportError:continue
  if m in roots or (m+'.'+s) in roots:result.add(key)
 return result
def build(r,base,packets):
 i=r['iid'];x=json.load(gzip.open(packets/(i+'.json.gz')));assert x['iid']==i and x['snapshot_id']==r['snapshot_id']
 q=json.loads(x['terminal_prefix'].split('\n',1)[1])['issue'];Q=tuple(norm(q));pos=defaultdict(list)
 for j,w in enumerate(Q):pos[w].append(j)
 c=set(w for w in Q if content(w));pairs=qkeys(q);keys={k for k,v in pairs}
 tree=files(base/(i+'.tgz'),r);roots={module(p) for p in r['rank'][:10]};old=set(r['rank'][:10]+r['extra']);V=[Counter() for x in range(6)];BM={}
 df=Counter(w for tf,*_ in tree.values() for w in c&tf.keys());N=len(tree);idf={w:math.log((N+1)/(df[w]+.5)) for w in c}
 lengths={p:sum(tf.values()) or 1 for p,(tf,*_) in tree.items()};avg=sum(lengths.values())/N;order={p:k for k,p in enumerate(r['rank'])}
 for p,(tf,lits,imports,calls) in tree.items():
  if p in old:continue
  cand=c&tf.keys();k=1.2*(.25+.75*lengths[p]/avg)
  BM[p]=sum(idf[w]*tf[w]*2.2/(tf[w]+k) for w in sorted(cand))
  if len(cand)>=2:
   for groups,terms in lits:
    h=terms&c
    if not h:continue
    value=sum(idf[w] for w in sorted(h));V[2][p]=max(V[2][p],value)
    if len(h)!=len(terms):continue
    V[1][p]=max(V[1][p],value)
    if aligns(groups,Q,pos):V[0][p]=max(V[0][p],value)
  if not keys or not calls:continue
  shapes=[(m,k,v) for m,k,v in calls if k in keys]
  if not shapes:continue
  imp=import_keys(p,imports,roots)
  tied={(k,v) for m,k,v in shapes if any(m==u or m.startswith(u+'.') for u in imp)}
  V[3][p]=len(tied&pairs);V[4][p]=len({k for k,v in tied});V[5][p]=len({(k,v) for m,k,v in shapes}&pairs)
 baseline=sorted(BM,key=lambda p:(-BM[p],order.get(p,99999),p));ranked=sorted(baseline,key=lambda p:order.get(p,99999))
 def arm(off):
  n=int(any(V[off].values()));a={name:sorted(baseline,key=lambda p:-V[off+j][p])[:n] for j,name in enumerate(('full','minus','alt'))}
  a.update(bm25=baseline[:n],rank=ranked[:n])
  return dict(n=n,arms=a,support=[sum(z>0 for z in V[off+j].values()) for j in range(3)])
 return dict(iid=i,npy=N,literals=int(len(c)>=2),pairs=len(pairs),M6=arm(0),M7=arm(3))
def main(base,packets,shards,idx):
 S=load(base/'cases.jl');assert len(S)==263
 out=Path(f'stage-{idx}.jl');seen=load(out) if out.exists() else {}
 for z,i in enumerate(sorted(S)):
  if z%shards!=idx or i in seen:continue
  if len(cache)>7500:cache.clear()
  row=build({k:S[i][k] for k in ('iid','rank','extra','snapshot_id','commit')},base,packets)
  with out.open('a') as f:f.write(json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')
  print(z,row['M6']['n'],row['M7']['n'],flush=True)
if __name__=='__main__':main(Path(sys.argv[1]),Path(sys.argv[2]),*map(int,sys.argv[3:]))
