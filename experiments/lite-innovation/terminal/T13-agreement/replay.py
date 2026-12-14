from base import *
def build(R):
 A=[{}for r in R];summ={}
 groups=defaultdict(list)
 for j,r in enumerate(R):groups[r['repo']].append(j)
 for g,J in groups.items():
  def a(j,k):return R[j]['arms'][k]
  def tie(j):return digest(('T13:'+R[j]['iid']).encode())
  def same(k,b,j):return a(j,k)==a(j,b)
  def conf(j,model='full',col=0):return R[j]['confidence'][model][col]
  quota=sum(same('full','D_near',j)for j in J)
  summ[g]=[quota,len(J)]
  def apply(name,arm,chosen):
   for j in J:A[j][name]=a(j,arm)if j in chosen else None
  def match(name,arm,key):
   chosen=sorted(J,key=lambda j:(key(j),tie(j)),reverse=True)[:quota]
   apply(name,arm,chosen)
  match('minus','full',conf);match('prob','full',lambda j:conf(j,col=1))
  match('uniform','full',lambda j:0)
  for b in ('D_near','D_gap','rank_near','rank_gap'):
   match('pure_'+b,b,lambda j:R[j]['proximity'][b])
  for k,b,name in [('full','D_near','full'),('full','D_gap','D_gap'),('full','rank_near','rank_near'),
                    ('full','rank_gap','rank_gap'),('rank_anchor','rank_near','both_rank'),('minus','D_near','no_rare'),
                    ('rank_anchor','D_near','rank_support'),('full','S_start','s_start'),('full','S_interval','s_interval')]:
   match(name,k,lambda j:(same(k,b,j),conf(j,k)))
   native=[j for j in J if same(k,b,j)]
   if name=='full':assert len(native)==quota
   else:apply(name+'_native',k,native)
  apply('always','full',J)
 Z=[act(y,a)for y,a in zip(R,A)]
 forks=[v for v in Z if v['picks']['full']!=v['picks']['minus']]
 assert len(Z)==263 and sum(q for q,n in summ.values())==21
 for k in A[0]:
  if k=='always' or k.endswith('_native'):continue
  assert all(sum(A[j][k]is not None for j in J)==summ[g][0]for g,J in groups.items())
 print('activated',summ,'forks',len(forks),len({v['repo']for v in forks}))
 seal('prediction.jsonl',''.join(dump(z)+'\n'for z in Z))
 seal('freeze.json',dump({k:sha(k)for k in ['PLAN.md','base.py','project.py','replay.py','input.jsonl','prediction.jsonl']})+'\n')
 print('Seal:',sha('prediction.jsonl'))
 assert len(forks)>=6 and len({v['repo']for v in forks})>=2
if __name__=='__main__':build(rows('input.jsonl'))
