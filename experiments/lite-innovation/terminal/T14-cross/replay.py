"""Check all complementary assignments, freezing public T13 nominations before scoring."""
from base import *
def profile(r,geometry='near'):
 a=r['arms'];C=r['confidence'];i=r['iid'];L=['rank_anchor','full'];G=['rank_'+geometry,'D_'+geometry]
 h=lambda j:digest((i+':T14:'+str(j)).encode())
 e=[a[k]for k in L+G]
 def margin(j):return max([C[k][0] for k in L if a[k]==j]+[-1])
 def freq(j):return e.count(j)
 def geom(j):return max([r['proximity'][k]for k in G if a[k]==j]+[-1])
 def result(j,confirmed,priority):return (j,int(confirmed),priority,h(j))
 def vote(q,gate):
  js=set(e)
  j=max(js,key=lambda j:(q(j),margin(j),h(j)))
  return result(j,gate(j),(q(j),margin(j)))
 def edges(E):
  d=Counter()
  for t in E:
   k,b=divmod(int(t),2)
   if a[L[k]]==a[G[b]]:d[a[L[k]]]+=1
  fallback={e[int(t)//2]for t in E}
  j=max(set(d)or fallback,key=lambda j:(d[j],margin(j),h(j)))
  return result(j,d[j]>0,(d[j],margin(j)))
 x={k:edges(s)for k,s in [('full','12'),('minus','03'),('order_learning','01'),('answer_learning','23'),('order_near','02'),('answer_near','13'),('mixed','0123')]}
 for t in '0123':x['cell'+t]=edges(t)
 x['any_two']=vote(freq,lambda j:freq(j)>=2)
 x['any_three']=vote(freq,lambda j:freq(j)>=3)
 x['learning_only']=vote(lambda j:margin(j),lambda j:True)
 x['geometry_only']=vote(lambda j:geom(j),lambda j:True)
 for t in [0,2]:
  cand=set(e[t:t+2]);j=max(cand,key=lambda j:(margin(j),h(j)))
  x['learn_agree' if not t else 'geo_agree']=result(j,len(cand)==1,(freq(j),margin(j)))
 return x
def resolve(R):
 U=[];A=[{}for r in R];groups=defaultdict(list)
 for j,r in enumerate(R):
  groups[r['repo']].append(j);p=profile(r);q=profile(r,'gap')
  p['alt_gap']=q['full'];p['alt_gap_minus']=q['minus']
  U.append(p)
 for g,J in groups.items():
  active=[j for j in J if U[j]['full'][1]]
  for k in U[0]:
   native=[j for j in J if U[j][k][1]]
   top=sorted(J,key=lambda j:U[j][k][1:],reverse=True)[:len(active)]
   if k=='full':assert set(top)==set(active)
   for j in J:
    a=U[j][k][0]
    A[j][k]=a if j in top else None
    if k!='full':A[j][k+'_native']=a if j in native else None
    if k in ('minus','any_two','mixed','learning_only'):A[j][k+'_same']=a if j in active else None
   assert sum(A[j][k]is not None for j in J)==len(active)
 Z=[act(y,a)for y,a in zip(R,A)]
 forks=[z for z in Z if z['picks']['full']!=z['picks']['minus']]
 assert len(Z)==263
 print('active',sum(a['full']is not None for a in A),'direct forks',len(forks),'in',len({v['repo']for v in forks}),'repos')
 # Store just activated incoming seats. Every ten-item list is deterministically reconstructed by act().
 seal('offer.jsonl',''.join(dump(dict(iid=x['iid'],arms=a))+'\n'for x,a in zip(R,A)))
 seal('freeze.json',dump({k:sha(k)for k in ['PLAN.md','base.py','replay.py','input.jsonl','offer.jsonl']})+'\n')
 print('Offers seal:',sha('offer.jsonl'))
 assert len(forks)>=6 and len({v['repo']for v in forks})>=2
 return Z
if __name__=='__main__':resolve(rows('input.jsonl'))
