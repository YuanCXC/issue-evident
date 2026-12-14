from predict_Q import *
from source_Y import feature
EXTRA=('full','direct_only','assigned_only','all_calls','name_only','rotate','include_named','single_assert','no_alias_discount')
ARMS=(*EXTRA,'two_near','two_interval','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 keys={'Q':ref['full'],'prior_top':ref['no_missing'],'two_near':ref['two_near'],'two_interval':ref['two_interval']}
 feat,stats=feature(x)
 valid={}
 for j,v in feat.items():
  k=x.keys[j]
  if k==first['full']:continue
  f=x.feasible(k)
  if f:valid[k]=(v,x.info(f[2]),-j)
 active={};pools={}
 for idx,arm in enumerate(EXTRA):
  selected=[k for k,(v,_,_) in valid.items() if v[idx]>0]
  keys[arm]=max(selected,key=lambda k:(valid[k][0][idx],*valid[k][1:])) if selected else ref['no_missing']
  active[arm]=int(bool(selected));pools[arm]=sorted(x.rank[k] for k in selected)
 return keys,{'pool':pools['full'],'pools':pools,'active':active,'stats':stats}
if __name__=='__main__':run_label('Y',decide,ARMS)
