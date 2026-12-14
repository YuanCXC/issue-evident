from score import *
def aux():
 R=rows('inputs.jsonl');P=rows('offers.jsonl');L={x['iid']:x for x in rows('labels.jsonl')}
 Z=resolve(R,P,'minus')
 earlier={'django-16408','matplotlib-22835'}
 named=earlier|{'matplotlib-23562','pytest-5413','sympy-13647','sympy-16988','matplotlib-23563','sympy-23117'}
 Q={}
 for label,drop in [('earlier30',earlier),('all_exposed',named)]:
  current=[z for z in Z if z['iid'].split('__')[-1]not in drop]
  r,_=evalgroup(current,L)
  Q[label]=dict(n=len(current),targets=r['targets'],hits={k:v['hits']for k,v in r['scores'].items() if k!='T7'})
 Q['direct_offers']=dict(no_change=sum(r['picks']['full']==r['picks']['minus'] and bool(r['inside'])for r in Z),
   full_inside=sum(r['inside'].get('full',0)for r in Z),minus_inside=sum(r['inside'].get('minus',0)for r in Z))
 print(Q);seal('cleancheck.json',dump(Q)+'\n')
if __name__=='__main__':aux()
