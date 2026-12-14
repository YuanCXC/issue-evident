from predict_Q import *
from source_V import extract_v as extract
EXTRA=('full','no_message','no_type','emitter','type_emitter','message_emitter','both_levels','any_call')
ARMS=(*EXTRA,'two_near','two_interval','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 keys={'Q':ref['full'],'prior_top':ref['no_missing'],'two_near':ref['two_near'],'two_interval':ref['two_interval']};feat,stats=extract(x)
 valid={}
 for k,v in feat.items():
  if k==first['full']:continue
  ok=x.feasible(k)
  if ok:valid[k]=(v,x.info(ok[2]),-x.rank[k])
 active={};pools={}
 for idx,arm in enumerate(EXTRA):
  selected=[k for k,(sc,_,_) in valid.items() if sc[idx]>0]
  keys[arm]=max(selected,key=lambda k:(valid[k][0][idx],*valid[k][1:])) if selected else ref['two_near']
  pools[arm]=sorted(x.rank[k] for k in selected);active[arm]=int(bool(selected))
 return keys,{'pool':pools['full'],'active':active,'pools':pools,'stats':stats}
if __name__=='__main__':run_label('V',decide,ARMS)
