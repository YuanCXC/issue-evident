"""Transform earlier frozen retrieval ranks into ordinals only; no target labels."""
from bench import *
r=Path(sys.argv[1]);cross=r/'cross.jl';pool=r/'pool.jl'
assert filehash(cross)=='85f8aca2cb5d5b7b42bcffe49b1b3ef2ad3d4aff5fcfbab5fd7dcd7420ae6658'
assert filehash(pool)=='6e14b8b8e32f8c5b7ec9c7d771d8cfb996ebb50b53e5c6f8c6f15a8fdf95c347'
p0=readmap(pool);cr=readmap(cross)
z={}
for iid,t in sorted(cr.items()):
 assert iid not in SKIP and not is_prior(iid)
 p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
 order={f:i for i,f in enumerate(sorted({k[0] for k in p['bound']}))}
 def rank(idx):return [order.get(p0[iid]['files'][i],-1) for i in idx]
 z[iid]={key:rank(t['loro'][key]) for key in ('P5','P5minus','fields')}
 z[iid]['main']=rank(t['main']['P5']);z[iid]['045']=rank(range(min(10,len(p0[iid]['files']))))
assert len(z)==263
Path('ranks_P.json').write_text(compact(z)+'\n')
