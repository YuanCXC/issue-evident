"""Project archived P125 pre-rankings to anonymous zero-based row numbers, before matching any labels.
Source within pinned 7674e774: runs/s3-function-locator/125-multiquery-rerank/20261126-candidates/candidates.jsonl.
"""
from bench import *
f=Path(sys.argv[1]);assert filehash(f)=='c1ad43c90e3c882c6c8a066e57f676906a52f620b1932c558e4e02f5cb06dfc3'
r=readmap(f);out={}
for iid in sorted(r):
 if iid in SKIP or is_prior(iid):continue
 p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
 keys={tuple(k['key']):j for j,k in enumerate(p['library'][:len(p['bound'])])}
 assert set(keys)==set(map(tuple,p['bound'])) and len(keys)==len(p['bound'])
 cand=r[iid]['cand']
 def table(x):
  seen=set();z=[]
  for a in cand[x]:
   file=a['path'];j=keys.get((file,a['qname']),-1)
   z.append([j,int(file not in seen)]);seen.add(file)
  return z
 out[iid]={x:table(x) for x in ('A','B')}
assert len(out)==263
Path('ranks_R2.json').write_text(compact(out)+'\n')
