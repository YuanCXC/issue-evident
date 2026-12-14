"""Use local, previously frozen Lite inputs; no patches/targets enter index creation."""
import json,sys
from pathlib import Path
from semantic import load
def prepare(R,metadata,archive):
 pool=load(R/'pool.jl');extra=load(R/'imports.jl');listed=load(R/'cross.jl');meta=load(metadata)
 assert len(listed)==263;out=[]
 for i in sorted(listed):
  row=dict(iid=i,rank=pool[i]['files'],extra=extra[i]['extra'],commit=meta[i]['base_commit'],snapshot_id=meta[i]['snapshot_id'])
  out.append(row)
 (archive/'cases.jl').write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in out))
if __name__=='__main__':prepare(*map(Path,sys.argv[1:]))
