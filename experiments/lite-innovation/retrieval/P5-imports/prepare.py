"""Read fixed rankings and copy minimal observation and snapshot metadata. Gold used only for safe deterministic skipping of common top-10 hits."""
import json,gzip,sys,glob,hashlib,pathlib,collections
from pathlib import Path
def read(path):return {r['iid']:r for r in map(json.loads,open(path))}
release,checkout,meta=map(Path,sys.argv[1:])
pool=read(release/'pool.jl');x=read(release/'cross.jl');F=read(release/'truth.jl')
s2=read(next(checkout.glob("runs/s2-recovery/112-*/*/rows.jsonl")))
s1=read(next(checkout.glob("runs/s1-file-selection/045-*/*singlelist300/rows.jsonl")))
g=read(meta)
rows=[];to=[];y=[]
for i,z in x.items():
 f=F[i]['file'];fs=pool[i]['files'];old=fs[:10]
 arms={'old':old}
 for tag in ('main','loro'):
  for k in ('P5','P5minus','fields'):arms[tag+'_'+k]=[fs[j] for j in z[tag][k]]
 forced=all(f in a for a in arms.values());need=not forced
 if need:to.append(i)
 y.append(dict(iid=i,gold=f))
 rows.append(dict(iid=i,repo=g[i]['repo'],commit=g[i]['base_commit'],snapshot_id=g[i]['snapshot_id'],arms=arms,rank=fs,model=s1[i]['files'],extra=s2[i]['extra'],frontier=s2[i]['frontier_in_pool'],nbase=s2[i]['cells']['s1_10_plus']['n_cand'],need=need))
assert len(to)==47 and len(rows)==263
for k,v in [('cases',rows),('gold',y)]:Path(k+'.jl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in v))
print('needed',len(to),'of',len(rows))
