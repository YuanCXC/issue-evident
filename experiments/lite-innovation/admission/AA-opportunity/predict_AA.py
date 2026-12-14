from predict_Q import *
from train_AA import train,PROFILES,SIZE
EXTRA=('full','positive_only','no_density','static_only','geometry_only','votes','nearest','visible','rotate')
ARMS=(*EXTRA,'two_near','two_interval','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 keys={'Q':ref['full'],'prior_top':ref['no_missing'],'two_near':ref['two_near'],'two_interval':ref['two_interval']}
 fit=MODELS[iid.split('__')[0]];rows=PROFILES[iid];valid={}
 anchors=defaultdict(list)
 for k in x.base[:10]:
  if k not in x.rank:continue
  lines=x.lib[x.rank[k]]['source_lines']
  if lines:anchors[k[0]].append(min(lines))
 def score(mask,arm):
  vocab=fit['uniform'] if arm=='no_density' else fit['coef']
  assert 0<=mask<1<<SIZE
  return round(sum(v[int(bool(mask&(1<<idx)))] for idx,v in enumerate(vocab)
                   if (arm!='positive_only' or mask&(1<<idx)) and (arm!='geometry_only' or idx>=8) and (arm!='static_only' or idx<8)),10)
 for pos,(j,mask) in enumerate(rows):
  k=x.keys[j];assert k!=first['full'] and k not in x.seen and x.rank[k]==j
  f=x.feasible(k);assert f
  loc=x.lib[j]['source_lines'];dist=min((abs(min(loc)-t) for t in anchors[k[0]]),default=10**7) if loc else 10**7
  lexical=x.info(f[2])
  v=[score(mask,arm) for arm in EXTRA[:5]]+[mask.bit_count(),-dist,lexical,score(rows[(pos+1)%len(rows)][1],'full')]
  valid[k]=(v,-dist,lexical,-j)
 for idx,arm in enumerate(EXTRA):
  keys[arm]=max(valid,key=lambda k:(valid[k][0][idx],*valid[k][1:])) if valid else ref['no_missing']
 return keys,{'pool':[j for j,m in rows],'active':{'full':int(bool(valid))}}
if __name__=='__main__':
 verify('freeze_AA.sha256')
 MODELS=train()
 run_label('AA',decide,ARMS)
