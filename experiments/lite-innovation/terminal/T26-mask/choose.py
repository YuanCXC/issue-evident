from base import *
def quota(R):
 count=Counter(r['repo']for r in R)
 N={g:52*n//len(R)for g,n in count.items()}
 for g in sorted(count,key=lambda g:(-(52*count[g]%len(R)),g))[:52-sum(N.values())]:N[g]+=1
 assert sum(N.values())==52
 return N
def resolve(R,P):
 n=quota(R);eligible={k:set()for k in P[0]['values']}
 for repo,u in n.items():
  ids=[i for i,r in enumerate(R)if r['repo']==repo]
  for k in eligible:
   eligible[k].update(sorted(ids,key=lambda i:(-P[i]['values'][k][1],digest(('T26-order:'+R[i]['iid']).encode())))[:u])
 assert all(len(v)==52 for v in eligible.values())
 result=[]
 for i,(r,p)in enumerate(zip(R,P)):
  assert r['iid']==p['iid'];z={'unchanged':None}
  for k,(j,v)in p['values'].items():
   assert j not in r['T21']and j not in r['D'] and 0<=j<r['count']
   z[k]=j if i in eligible['full']else None
   z['own_'+k]=j if i in eligible[k]else None
  assert z['full']==z['own_full'];result.append(z)
 return result
if __name__=='__main__':
 R=rows('inputs.jsonl');V=resolve(R,rows('offers.jsonl'))
 for k in V[0]:
  forks=[r['repo']for r,v in zip(R,V)if v['full']!=v[k]]
  print(k,len(forks),len(set(forks)))
