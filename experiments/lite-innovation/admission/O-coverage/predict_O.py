from bench import *
NAMES=('full','no_cover','no_credit','sequential','by_interval','catalogue','always')
def go(d,iid,s,arms):
 out={n:arms['near'] for n in NAMES};meta=Counter();pools={}
 if arms['near']:return out,meta,pools
 meta['inactive']=1;x=Context(d,iid)
 if not x.active:return out,meta,pools
 seats=[n for n in range(len(x.table)) if not protect(x,n)]
 if not seats:return out,meta,pools
 meta['with_seats']=1
 def support(c):return (words(c['source'])|words(c['qname']))&x.q
 prior=[support(render(x.lib[i],n)) for n,i in enumerate(x.table)]
 freq=Counter(w for row0 in prior for w in row0)
 loc={k:(min(x.lib[j]['source_lines']),max(x.lib[j]['source_lines'])) for k,j in x.rank.items() if x.lib[j]['source_lines']}
 paths={k[0] for k in x.base[:10]}
 ahead=defaultdict(list)
 for t in x.base[:10]:
  if t in loc:ahead[t[0]].append(loc[t])
 quality={}
 for k in x.by:
  if k in x.seen or k[0] not in paths or k not in loc or not ahead[k[0]]:continue
  a,b=loc[k]
  quality[k]=(min(abs(a-c) for c,e in ahead[k[0]]),min(max(0,a-e,c-b) for c,e in ahead[k[0]]))
 pairs=[];caps={}
 for n in seats:
  at(x,n);diff={w for w in prior[n] if freq[w]==1}
  meta['seats']+=1;meta['seats_with_private_term']+=bool(diff);caps[n]=x.lim
  for k,(dist,itvl) in quality.items():
   y=x.feasible(k)
   if y is None:continue
   j,c,v=y;new=support(c)
   pairs.append((n,k,dist,itvl,x.info(v),x.rank[k],x.lim,not(diff-new),not diff))
 meta['pairs']=len(pairs)
 if len({r[1] for r in pairs})<2:return out,meta,pools
 meta['eligible']=1
 preserved=[r for r in pairs if r[7]]
 enabled=bool(preserved)
 meta['activated']=int(enabled);meta['pairs_with_incoming_credit']=sum(r[7] and not r[8] for r in pairs)
 meta['admissible_pairs']=len(preserved)
 for arm in NAMES:
  if not enabled and arm!='always':continue
  candidates=pairs if arm in ('no_cover','always') else [r for r in pairs if r[8]] if arm=='no_credit' else preserved
  if not candidates:continue
  pools[arm]=sorted(set(r[5] for r in candidates))
  def rank(r):
   n,k,start,inter,info,index,lim,_,_=r
   if arm=='catalogue':return (index,-lim,-n)
   if arm=='sequential':return (-lim,-n,start,-info,index)
   return (inter if arm=='by_interval' else start,-info,index,-lim,-n)
  n,k,*_=min(candidates,key=rank);at(x,n)
  c=x.feasible(k);assert c
  out[arm]=row(x,k)
  if arm=='full':
   assert set(freq)<=set().union(*(old for j,old in enumerate(prior) if j!=n),support(c[1]))
   meta['used_incoming_credit']=int(bool({w for w in prior[n] if freq[w]==1}))
 return out,dict(meta),pools
if __name__=='__main__':main('O',go)
