"""Read-only projection. stdlib 3.12. No checkout imports, no code execution."""
import ast, gzip, hashlib, json, re, sys, tarfile, warnings
from pathlib import Path
from collections import Counter,defaultdict
warnings.filterwarnings("ignore",category=SyntaxWarning)
PIN='e136f62d289b4b92af3a233667f77d8f6e83e987'
P194='194-s3-behavior-evidence-planning/20261206-bound-verified/packets'
P200='200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P213='213-s3-redundant-seat-review/20261208-same-width/rows.jsonl'
P214='214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
BLOBS={P200:'868879c47e439f49be842f94ff9ef5d317936a40',P213:'2a79c8d3065fb83a1ec001f582ee95373b228340',P214:'149d0b8d94910395e5d500837f41fc40c84a82d2'}
def sha(b): return hashlib.sha256(b).hexdigest()
def line(x): return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n'
def load(p,keys,keep=None):
 out={}
 for v in map(json.loads,open(p,encoding='utf-8')):
  i=v['iid']
  if keep is not None and i not in keep:continue
  assert i not in out
  out[i]={k:v[k] for k in keys}
 return out
def gid(p):
 b=p.read_bytes()
 return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\x00'+b).hexdigest()
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories)(?:/|[.\-_]|$)')
def source(path,commit,expected,targets):
 """Stateless cold file lengths and independent offline parity checks, not an inference API."""
 assert sha(path.read_bytes())==expected
 n=0;sizes={};data={}
 if not targets:return {},{}
 with tarfile.open(path,'r:gz') as archive:
  for f in archive:
   root,_,p=f.name.partition('/');assert root.endswith('-'+commit)
   if p not in targets:continue
   assert p.endswith('.py') and f.isfile() and not p.startswith('/') and '..' not in p.split('/')
   assert p not in sizes and 0<f.size<8000000
   sizes[p]=f.size;n+=f.size;assert n<100000000
   if not deny.search(p):data[p]=archive.extractfile(f).read().decode('utf-8',errors='replace')
   if len(sizes)==len(targets):break
 assert set(sizes)==targets
 return sizes,data
func=(ast.FunctionDef,ast.AsyncFunctionDef)
scope=(*func,ast.ClassDef)
omit=(*scope,ast.Lambda,ast.GeneratorExp,ast.ListComp,ast.SetComp,ast.DictComp)
def parse(s):
 by=defaultdict(list)
 try:root=ast.parse(s)
 except (SyntaxError,ValueError):return by
 def walk(n,p):
  if isinstance(n,scope):p=(*p,n.name)
  if isinstance(n,func):by['.'.join(p)].append(n)
  for child in ast.iter_child_nodes(n):walk(child,p)
 walk(root,())
 return by
def name(x):
 a=[]
 while isinstance(x,ast.Attribute):a.insert(0,x.attr);x=x.value
 return '.'.join([x.id,*a]) if isinstance(x,ast.Name) else ''
def scan(d,c):
 """A fresh implementation of visible-name/string attributes without importing target or project code."""
 qname=c['key'][1];rows=set(c['source_lines'])
 z=d.get(qname.replace('.<locals>.','.'),())
 if len(z)!=1:
  z=[v for v in z if rows and v.lineno<=min(rows)<=max(rows)<=v.end_lineno]
 names=defaultdict(set);strings=[]
 if len(z)!=1:return None,names,strings
 fn,=z
 doc=fn.body[0].value if isinstance(fn.body[0],ast.Expr) else None
 todo=list(fn.body)
 while todo:
  x=todo.pop()
  if isinstance(x,omit):continue
  todo.extend(ast.iter_child_nodes(x))
  if isinstance(x,(ast.Name,ast.Attribute)) and x.lineno in rows and (v:=name(x)):
   names[v].add(x.lineno)
   if isinstance(x,ast.Attribute):names[x.attr].add(x.lineno)
  if isinstance(x,ast.keyword) and x.arg and x.lineno in rows:names[x.arg].add(x.lineno)
  if isinstance(x,ast.Constant) and isinstance(x.value,str) and x is not doc:
   r=set(range(x.lineno,x.end_lineno+1))
   if r<=rows:strings.append((x.value,r))
 for x in ast.walk(fn.args):
  if isinstance(x,ast.arg) and x.lineno in rows:names[x.arg].add(x.lineno)
 if fn.lineno in rows:
  names[qname]=names[fn.name]={fn.lineno}  # 214 assigns visible headers last, replacing bare-name body positions
 return fn,names,strings
CODE=re.compile(r'\b[A-Z][A-Z_]{0,6}[0-9]{3,5}\b')
def verify(attrs,f):
 fn,names,strings=attrs;kind,val=f[:2]
 if fn is None:return []
 if kind=='frame':return [f[2]] if fn.lineno<=f[2]<=fn.end_lineno else []
 if kind=='symbol':return sorted({n for k,v in names.items() if k==val or k.endswith('.'+val) for n in v})
 assert kind in ('diagnostic','message','literal')
 return sorted({n for s,r in strings if (val in CODE.findall(s) if kind=='diagnostic' else val in s if kind=='message' else s==val) for n in r})
def hint(c,f):
 """A preview only; no syntax check outside the price oracle."""
 typ,v=f[:2]
 if typ=='frame':return 1
 seq=[a.partition(': ')[2] for a in c['text'].splitlines()[1:] if re.match('^[0-9]+: ',a)]
 if typ=='symbol':return int(any(v in a.split('#',1)[0] for a in seq))
 return int(any(v in a and ('"' in a or "'" in a) and not a.lstrip().startswith('#') for a in seq))
def project(runs,down,docs,pool,output):
 src=load(down/'cases.jl',('repo','commit','snapshot_id'));spl=load(pool,('split','skip'),src)
 dig={}
 for f in sorted(docs.glob('doc-*.jl')):
  pp=load(f,('sha256',),src);assert not set(pp)&set(dig);dig.update(pp)
 assert set(dig)==set(src)==set(spl)
 assert Counter(s['split'] for s in spl.values() if not s['skip'])=={'discovery':177,'audit':86}
 for path,d in BLOBS.items():assert gid(runs/path)==d
 ix=load(runs/P200,('extra',),src);base=load(runs/P213,('reference','with_evidence'),src)
 audit=load(runs/P214,('original','facts','orders','checked_new'),src)
 assert ix.keys()==base.keys()==audit.keys()==src.keys()
 ledger=[];stats=Counter();out=[]
 for idx,i in enumerate(sorted(src)):
  if idx%40==0: print('project',idx,flush=True)
  row=src[i];rec=audit[i];old=base[i]['reference'];new=base[i]['with_evidence']
  assert old==rec['original'] and len(old+new)==len(set(old+new))
  assert re.fullmatch('[a-zA-Z0-9_.-]+',i)
  blob=(runs/P194/(i+'.json.gz')).read_bytes();card=json.loads(gzip.decompress(blob))
  assert card['iid']==i and card['snapshot_id']==row['snapshot_id']
  lib=card['library']+ix[i]['extra']; ids={int(k):v for k,v in rec['facts'].items()}
  assert set(ids)<=set(old+new)
  paths=sorted({lib[j]['key'][0] for j in ids});seen=sorted({tuple(u['fact']) for L in ids.values() for u in L})
  lengths,materials=source(down/(i+'.tgz'),row['commit'],dig[i]['sha256'],set(paths))
  stats['issues']+=1;stats['active_files']+=len(lengths);stats['static_reparsed_files']+=len(materials)
  parsed={p:parse(x) for p,x in materials.items()}
  elems=[];hidden=[]
  for group,seq in [(0,old),(1,new)]:
   for pos,j in enumerate(seq):
    if j not in ids:continue
    c=lib[j];path=c['key'][0];fi=paths.index(path)
    attrs=scan(parsed[path],c) if path in parsed else None
    for a in ids[j]:
     f=tuple(a['fact']);flag=int(bool(a['lines']))
     if attrs is not None:
      assert verify(attrs,f)==a['lines'],(idx,group,pos,f[0])
      stats['parity_atoms']+=1
     else:stats['metadata_only_atoms']+=1
     elems.append([group,pos,fi,seen.index(f),hint(c,f) if attrs is not None else 0]);hidden.append(flag)
  anon=sha(i.encode())[:16]
  ref=sorted([new.index(int(j)),seen.index(tuple(f))] for j,fs in rec['checked_new'].items() for f in fs)
  order=[new.index(j) for j in rec['orders']['D']]
  out.append(dict(id=anon,repo=row['repo'],split=spl[i]['split'],bytes=[lengths[p] for p in paths],types=[f[0] for f in seen],raw=elems,bits=hidden,expected=ref,order=order))
  ledger.append([anon,sha(blob),dig[i]['sha256']])
 stats['packets_sha256']=sha(line(ledger).encode());stats['commit']=PIN;stats['blobs']=BLOBS
 output.mkdir(parents=True,exist_ok=True)
 data=''.join(map(line,out)).encode();(output/'atoms.jsonl').write_bytes(data);stats['projected_sha256']=sha(data)
 (output/'projection.json').write_text(json.dumps(dict(stats),indent=2,sort_keys=True)+'\n')
 print(dict(stats))
if __name__=='__main__':project(*map(Path,sys.argv[1:]))
