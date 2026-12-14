from score import *
def extra():
 R=rows('prediction.jsonl');X=rows('inputs.jsonl');L={x['iid']:x for x in rows('labels.jsonl')}
 # Previously reported S/T13 instances, for sensitivity only. None affects selection.
 old={'matplotlib-23562','pytest-5413','sympy-13647','sympy-16988','matplotlib-23563','sympy-23117'}
 d={}
 for name,g in [('all',R),('fork',[x for x in R if x['picks']['full']!=x['picks']['minus']]),('audit',[x for x in R if x['audit']]),('drop_prior',[x for x in R if x['iid'].split('__')[-1]not in old])]:
  count=lambda u:sum(bool(set(x[u])&set(L[x['iid']]['gold']))for x in g)
  z,_=evalgroup(g,L)
  d[name]=dict(n=len(g),targets=z['targets'],active=sum(bool(x['eligible'])for x in g),pool_targets=count('pool'),eligible_targets=count('eligible'),hits={k:p['hits']for k,p in z['scores'].items()})
 d['scanned']=[sum(r['stats'][j]for r in X if 'stats'in r)for j in range(3)]
 d['inherited']=sum(len(x['eligible'])for x in R)
 print(d);seal('opportunity.json',dump(d)+'\n')
if __name__=='__main__':extra()
