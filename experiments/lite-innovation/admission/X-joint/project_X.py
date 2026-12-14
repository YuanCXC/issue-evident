"""Read candidate sets, not answers. Usage: python -B project_X.py path_to_R2 path_to_T path_to_U path_to_V."""
from bench import *
expected=('f5fa703fc3c8e2c96ecd36e31bdd9aa2c7d7b9e37f32d6335d0a17a72e2456d1','b7b401c303ce05c2d35e4747586ec2843b206fa488e166a58f6b132700cd14b1','593096673f1b77e540d3a397b7115f376e4c87b7b1874095492923c76b5be014','c273a751c28a5ac7e02fab80e5daad085a5c7e99b066cee6be302233441e04ab')
def main(args):
 assert len(args)==4
 out={}
 for name,d,h in zip(('R2','T','U','V'),args,expected):
  f=Path(d)/'results'/(name+'.jsonl');assert filehash(f)==h
  for i,r in readmap(f).items():
   assert not is_prior(i) and i not in SKIP
   if len(r['arms']['full']['swaps'])!=2:continue
   meta=r['meta']
   if name=='R2':idx=meta['A_pool']
   elif name=='T':idx=meta['pool']
   else:idx=set().union(*meta['pools'].values())
   out.setdefault(i,[]).append(sorted(set(idx)))
 assert len(out)==187 and all(len(a)==4 for a in out.values())
 Path('sources_X.json').write_text(compact(dict(sorted(out.items())))+'\n')
if __name__=='__main__':main(sys.argv[1:])
