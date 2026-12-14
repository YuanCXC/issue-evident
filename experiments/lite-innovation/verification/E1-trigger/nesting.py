"""Post-hoc, source-level containment check. Not used to select or score."""
from source import *
import sys
def main(plan,folder,digests):
 meta=rows(folder/'cases.jl',['repo','commit'])
 checks=rows(plan,['checks'],meta,'183191648c6b0c91a1767c533bac1eecf51ca07d')
 src_hash={i:r['sha256'] for f in digests.glob('doc-*.jl') for i,r in rows(f,['sha256']).items()}
 counts=collections.Counter()
 for i,p in zip(sorted(meta),map(json.loads,P('predictions.jsonl').open()),strict=True):
  assert p['id']==sha(i.encode())[:16]
  for c,all_arms in zip(checks[i]['checks'],p['out'],strict=True):
   a,b=all_arms[0]
   if not (a and b):continue
   assert a[:4]==b[:4];key=c['path']
   docs,_=sources(folder,i,meta[i],src_hash[i],{key})
   root=ast.parse(docs[key]);shape=lambda t:[t.lineno,t.col_offset,t.end_lineno,t.end_col_offset]
   outer=[n for n in ast.walk(root) if isinstance(n,ast.stmt) and shape(n)==a[4:]]
   assert len(outer)==1
   inner=[n for n in ast.iter_child_nodes(outer[0]) if isinstance(n,ast.expr) and shape(n)==b[4:]]
   assert len(inner)==1
   counts[type(outer[0]).__name__+' directly contains '+type(inner[0]).__name__]+=1
 print(j(dict(counts)))
if __name__=='__main__':main(*map(P,sys.argv[1:]))
