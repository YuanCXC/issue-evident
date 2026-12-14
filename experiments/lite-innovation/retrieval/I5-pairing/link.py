"""Subtract every contribution from the candidate file. Integer sums make leave-out exact."""
from terms import *
UNIT=1<<24
def learn(D,Q,query):
 frequencies=Counter(s for r in D.values() if r[6] for s in r[6])
 grouped=defaultdict(list);stats=Counter()
 for (p,k),r in sorted(D.items()):
  if not r[6] or not r[7] or not r[8]:continue
  stats['possible']+=1
  if any(frequencies[s]>1 for s in r[6]):stats['duplicate_excluded']+=1;continue
  grouped[p].append((r[8]&Q,r[7]-query))
 info=defaultdict(dict);n=0;counts=Counter();files={}
 for p,rows in grouped.items():
  size=len(rows)
  if size<2:continue
  n+=size;cx=Counter(w for xs,_ in rows for w in xs);cy=Counter(w for _,ys in rows for w in ys)
  files[p]=(size,cy);counts.update(cy)
  if not cx:continue
  joint=Counter();shift=Counter()
  for j,(xs,ys) in enumerate(rows):
   joint.update((x,y) for x in xs for y in ys)
   shift.update((x,y) for x in xs for y in rows[(j+1)%size][1])
  for x,u in cx.items():
   for y,v in cy.items():
    exp=(u*v*UNIT+size//2)//size;h=joint[x,y];a=shift[x,y]
    info[x,y][p]=(h,a,exp,int(h*size>u*v),int(a*size>u*v),int(h>0),1)
 stats.update(dict(nontrivial_files=len(files),paired_sources=n))
 inv=defaultdict(list)
 for (x,y),obs in info.items():
  if len(obs)<2:continue
  tot=tuple(map(sum,zip(*obs.values())))
  inv[y].append((x,tot,obs));stats['associations']+=1
 zero=(0,)*7
 @functools.lru_cache(160000)
 def contributions(p,y):
  local,c=files.get(p,(0,{}));N=n-local;df=counts[y]-c.get(y,0)
  if df<=0:return ()
  idf=math.log((N+1)/(df+.5));out=[]
  for x,t,obs in inv[y]:
   z=obs.get(p,zero);a,b,e,na,nb,pa,ne=(u-v for u,v in zip(t,z))
   if ne<2:continue
   expected=e/UNIT
   a1=math.log((1+a)/(1+expected))*idf if na>=2 and a>expected else 0.
   b1=math.log((1+b)/(1+expected))*idf if nb>=2 and b>expected else 0.
   pair=math.log1p(a)*idf if pa>=2 else 0.
   out.append((x,a1,math.log1p(expected)*idf,b1,pair))
  return tuple(out)
 def heuristic(k):
  p,_=k;r=D[k];a=b=c=d=0.
  for y in r[7]-query:
   if y not in inv:continue
   for x,l,m,o,u in contributions(p,y):
    if x not in r[9]:a=max(a,l);b=max(b,m);c=max(c,o);d=max(d,u)
  return a,b,c,d
 return heuristic,dict(stats)
