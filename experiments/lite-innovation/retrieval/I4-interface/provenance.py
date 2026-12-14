"""Source integrity only; compares compressed archives and packet bytes to earlier locked records."""
from pathlib import Path
import json,hashlib,sys
def verify(R,A,P,D):
 ids={x['iid'] for x in map(json.loads,(R/'cross.jl').open())}
 records={x['iid']:x['sha256'] for p in sorted(D.glob('doc-*.jl')) for x in map(json.loads,p.open())}
 assert len(ids)==263 and set(records)==ids
 J=json.load(open(R/'lineage.json'));assert J['commit']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
 hashes={Path(k).name:v for k,v in J['inputs'].items() if '194-s3-behavior-evidence-planning/' in k and '/packets/' in k}
 pairs=[]
 for i in sorted(ids):
  h=hashlib.sha256((A/(i+'.tgz')).read_bytes()).hexdigest();assert h==records[i]
  p=i+'.json.gz';r=(P/p).read_bytes();g=hashlib.sha1(b'blob %d\0'%len(r)+r).hexdigest()
  assert g==hashes[p]
  pairs.append((i,h,g))
 digest=hashlib.sha256(json.dumps(pairs,separators=(',',':')).encode()).hexdigest()
 return dict(archives_verified=len(pairs),packets_verified=len(pairs),ordered_input_digest=digest)
if __name__=='__main__':print(json.dumps(verify(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
