"""Static pre-fix imports. Read tar streams only. No imports of target code."""
import ast,collections,hashlib,itertools,json,sys,tarfile,warnings
from pathlib import Path
from collections import defaultdict,Counter
from importlib.util import resolve_name
warnings.simplefilter('ignore',SyntaxWarning)
def read(fn):return {r['iid']:r for r in map(json.loads,open(fn))}
def module(p):return (p[:-12] if p.endswith('/__init__.py') else p[:-3]).replace('/','.')
def targets(node,package):
 if isinstance(node,ast.Import):return {v.name for v in node.names}
 if not isinstance(node,ast.ImportFrom):return set()
 m=node.module or ''
 if node.level:
  try:m=resolve_name('.'*node.level+m,package)
  except ImportError:return set()
 return ({m} if m else set())|{(m+'.' if m else '')+v.name for v in node.names}
def snapshot(r,all_files=False):
 i=r['iid'];fn=Path(i+'.tgz');sha=hashlib.sha256(fn.read_bytes()).hexdigest()
 seen=set();src={};nbytes=0
 with tarfile.open(fn,'r:gz') as bundle:
  for f in bundle:
   stem,_,p=f.name.partition('/')
   assert stem.endswith('-'+r['commit']),stem
   if not p.endswith('.py') or not f.isfile():continue
   assert p not in seen and not p.startswith('/') and '..' not in p.split('/')
   seen.add(p)
   if (all_files or p in r['rank'] or p in r['extra']) and f.size<8000000:
    nbytes+=f.size;assert nbytes<=200000000
    src[p]=bundle.extractfile(f).read().decode('utf8',errors='replace')
 return sha,seen,src
def imports(paths,src,seeds):
 table=defaultdict(set)
 for p in paths:
  m=module(p);bits=m.split('.');table[m].add(p)
  for ix in range(len(bits)-1):table['.'.join(bits[ix:])].add(p)
 adj={}
 for p in sorted(seeds):
  adj[p]=set()
  if p not in src:continue
  pkg=module(p) if p.endswith('/__init__.py') else module(p).rpartition('.')[0]
  try:z=ast.parse(src[p])
  except (SyntaxError,ValueError):continue
  for node in ast.walk(z):
   for name in targets(node,pkg):
    res=table.get(name,set())-{p}
    if len(res)==1:adj[p]|=res
 return {p:sorted(v) for p,v in adj.items()}
def calc(r,ranking,adj):
 def one(a):
  neighbors=set().union(*(adj.get(p,[]) for p in a))-set(a)
  pool=[p for p in ranking if p not in a][:290];ranked=[p for p in pool if p in neighbors]
  return dict(imports=ranked[:5],frontier=len(ranked))
 return {k:one(v) for k,v in r['arms'].items()}
def single(r):
 i=r['iid'];sha,paths,src=snapshot(r);seeds=set().union(*r['arms'].values())
 adj=imports(paths,src,seeds);trial=calc(r,r['rank'],adj)
 return dict(iid=i,sha256=sha,nfiles=len(paths),missing=sorted(seeds-paths),adj=adj,trial=trial,baseline=trial['old']['imports']==r['extra'],short=[k for k,v in trial.items() if len(v['imports'])<5])
def main():
 c=read('cases.jl');res=Path('graph.jl')
 old=read(res) if res.exists() else {}
 for i,r in c.items():
  if not r['need'] or i in old or not Path(i+'.tgz').exists():continue
  row=single(r);old[i]=row
  with res.open('a') as f:f.write(json.dumps(row,sort_keys=True,separators=(',',':'))+'\n')
  print(i,row['baseline'],len(row['short']),len(row['missing']),flush=True)
 print('total',len(old),Counter((r['baseline'],not r['short']) for r in old.values()))
if __name__=='__main__':main()
