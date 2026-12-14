from predict_Q import *
from fractions import Fraction
SOURCES=json.loads(Path('sources_X.json').read_text())
EXTRA=('full','no_chance_gate','unweighted','rotate','drop_A','drop_plan','drop_call','drop_error')
ARMS=(*EXTRA,'two_near','two_interval','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 keys={'Q':ref['full'],'prior_top':ref['no_missing'],'two_near':ref['two_near'],'two_interval':ref['two_interval']}
 valid={}
 for k in x.by:
  if k==first['full'] or k in x.seen:continue
  b=x.feasible(k)
  if b:valid[x.rank[k]]=(k,x.info(b[2]))
 order=sorted(valid);N=len(order);give={j:v for v,j in enumerate(order)};assert N>0
 raw=[set(ids) for ids in SOURCES[iid]]
 assert all(ids<=valid.keys() for ids in raw)
 active={};pools={};const={'drop_A':0,'drop_plan':1,'drop_call':2,'drop_error':3}
 for name in EXTRA:
  sets=raw
  if name=='rotate':sets=[{order[(give[j]+q+1)%N] for j in ids} for q,ids in enumerate(raw)]
  if name in const:sets=[a for t,a in enumerate(raw) if t!=const[name]]
  options={}
  for j in set().union(*sets):
   ns=[len(a) for a in sets if j in a]
   if len(ns)<2:continue
   expected=Fraction(math.prod(ns),N**(len(ns)-1))
   if name not in ('no_chance_gate','unweighted') and expected>=1:continue
   score=len(ns) if name=='unweighted' else -expected
   options[j]=(score,valid[j][1],-j)
  keys[name]=valid[max(options,key=options.get)][0] if options else ref['no_missing']
  active[name]=int(bool(options));pools[name]=sorted(options)
 return keys,{'pool':pools['full'],'pools':pools,'active':active,'stats':{'eligible_identities':N}}
if __name__=='__main__':run_label('X',decide,ARMS)
