from choose import *
def score():
 for f,h in json.loads(Path('freeze.json').read_text()).items():assert sha(f)==h
 R=rows('inputs.jsonl');P=rows('offers.jsonl');A=resolve(R,P);assert A==rows('actions.jsonl')
 L=rows('labels.jsonl');assert len(L)==len(A)==len(R)==263 and all(r['iid']==l['iid']for r,l in zip(R,L))
 prior=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 subsets=dict(all=range(263),audit=[i for i,r in enumerate(R)if r['audit']],transfer=[i for i,r in enumerate(R)if r['transfer']],stricter=[i for i,r in enumerate(R)if r['iid'].split('__')[-1]not in prior])
 out={};paired=[]
 for title,ids in subsets.items():
  Z=defaultdict(Counter);B=defaultdict(lambda:defaultdict(Counter));T=defaultdict(set);pool=Counter()
  for i in ids:
   r=R[i];a=A[i];g=set(L[i]['gold']);n=L[i]['n'];old=r['old'];before=set(r['T21'])
   def after(v):
    z=before if v is None else (before-{old})|{v}
    assert len(z)==10;return z
   full=after(a['full']);active=a['full']is not None
   true_left=g-before-set(r['D'])
   pool.update(ready=sum([bool(true_left)]),active_ready=int(active and bool(true_left)),active_lost=int(active and old in g),oracle_full_active=int(active and a['full']in g),best_full_all=int(P[i]['values']['full'][0]in g),possible_proposal=int(any(u[0]in g for u in P[i]['values'].values())))
   for k,v in a.items():
    t=after(v);hit=len(g&t);gain=sorted((full-t)&g);harm=sorted((t-full)&g)
    p=dict(n=1,targets=n,hit=hit,act=int(v is not None),added=len((t-before)&g),lost=len((before-t)&g),one=int(n==hit==1),any=int(hit>0),multi=int(n==hit and n>1),full_gain=len(gain),full_loss=len(harm),full_diff=int(full!=t))
    Z[k].update(p);B[r['repo']][k].update(p)
    if full!=t:T[k].add(r['repo'])
    if title=='all'and(gain or harm):paired.append(dict(iid=r['iid'],arm=k,full_gain=gain,full_loss=harm))
  for k in Z:Z[k]['diff_repos']=len(T[k])
  if title=='all':
   for repo,c in B.items():assert all(x['act']==quota(R)[repo]for k,x in c.items()if k!='unchanged')
   assert Z['unchanged']['hit']==194 and Z['full']['act']==52
  out[title]=dict(report=Z,by_repo=B if title=='all'else {},pool=pool)
  print(title,pool if title=='all'else '',{k:(z['hit'],z['added'],z['lost'])for k,z in Z.items()if title=='all'or k in ('full','miss','self_visible','unchanged')})
 seal('results.json',dump(out)+'\n');seal('paired.jsonl',''.join(dump(v)+'\n'for v in paired))
if __name__=='__main__':score()
