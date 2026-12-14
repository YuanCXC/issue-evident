"""Export only a retrospective hash checklist for one total-hit contrast. Never runs inference."""
from verify import load,HERE,Path,argparse
def required(ref,left,right,part):
 R,G,A,Z,total=load(ref)
 for i in sorted(R):
  r=R[i]
  if part=='internal' and r['split']!='audit':continue
  if part=='transfer' and r['secondary']!='transfer':continue
  if A[left][i]==A[right][i]:continue
  for a in [left,right]:
   z=Z[i,A[a][i]]
   if z['min']!=z['max']:yield (i,a,z['prompt'])
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('intake',type=Path,nargs='?',default=HERE.parent/'T10-intake');p.add_argument('--left',default='AA.full');p.add_argument('--right',default='AA.positive_only');p.add_argument('--part',choices=['all','internal','transfer'],default='all')
 a=p.parse_args()
 for row in required(a.intake,a.left,a.right,a.part):print(*row,sep='\t')
