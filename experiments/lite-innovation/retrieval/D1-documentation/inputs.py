"""Build public metadata manifest locally, using only predeclared rows, no answer fields."""
from pathlib import Path
import sys,json
def read(path):return {r['iid']:r for r in map(json.loads,open(path))}
def main(frontend,meta,out):
 f=Path(frontend);base=read(f/'pool.jl');names=read(f/'cross.jl');records=read(meta)
 assert len(names)==263
 with open(Path(out)/'cases.jl','w') as fp:
  for i in sorted(names):
   r=records[i];item=dict(iid=i,commit=r['base_commit'],repo=r['repo'],snapshot_id=r['snapshot_id'],rank=base[i]['files'])
   fp.write(json.dumps(item,separators=(',',':'))+'\n')
if __name__=='__main__':main(*sys.argv[1:])
