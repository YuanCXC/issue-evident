"""Robustness-based selective replacement; two nested development repository exclusions."""
from predict_Q import *
from train_AA import PROFILES,discover,fit,SIZE
EXTRA=('full','no_stability','no_unique','AA','positive_guard','positive_AA','no_density_guard','Q_guard')
ARMS=(*EXTRA,'two_near','two_interval','Q','prior_top')
def train_nested():
 marks=discover();out={}
 for repo in sorted({i.split('__')[0] for i in PROFILES}):
  allowed={i:g for i,g in marks.items() if i.split('__')[0]!=repo}
  folds=['all']+sorted({i.split('__')[0] for i,g in allowed.items() if g})
  out[repo]={fold:fit({i:g for i,g in allowed.items() if i.split('__')[0]!=fold},repo) for fold in folds}
 Path('results/AB_fit.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 return out
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 keys={'Q':ref['full'],'prior_top':ref['no_missing'],'two_near':ref['two_near'],'two_interval':ref['two_interval']}
 fits=MODELS[iid.split('__')[0]];rows=PROFILES[iid];valid={}
 anchors=defaultdict(list)
 for k in x.base[:10]:
  if k not in x.rank:continue
  lines=x.lib[x.rank[k]]['source_lines']
  if lines:anchors[k[0]].append(min(lines))
 for j,mask in rows:
  k=x.keys[j];assert k!=first['full'] and k not in x.seen and x.rank[k]==j
  f=x.feasible(k);assert f
  loc=x.lib[j]['source_lines'];dist=min((abs(min(loc)-t) for t in anchors[k[0]]),default=10**7) if loc else 10**7
  valid[k]=(mask,-dist,x.info(f[2]),-j)
 assert valid
 counts=Counter(m for j,m in rows)
 info={};active={}
 def evaluate(mode):
  choices=[]
  for fold,learned in fits.items():
   vocab=learned['uniform'] if mode=='no_density' else learned['coef']
   score={m:round(sum(val[int(bool(m&(1<<col)))] for col,val in enumerate(vocab)
                         if mode!='positive' or m&(1<<col)),10) for m in counts}
   choices.append(max(valid,key=lambda k:(score[valid[k][0]],*valid[k][1:])))
  winner=choices[0];mask=valid[winner][0];stable=len(set(choices))==1;unique=counts[mask]==1
  info[mode]=[int(stable),int(unique),len(choices),len(set(choices)),counts[mask]]
  return winner,stable,unique
 ordinary,stable,unique=evaluate('AA');pos,ps,pu=evaluate('positive');raw,rs,ru=evaluate('no_density')
 for arm,k,condition in [('full',ordinary,stable and unique),('no_stability',ordinary,unique),('no_unique',ordinary,stable),('AA',ordinary,True),('positive_guard',pos,ps and pu),('positive_AA',pos,True),('no_density_guard',raw,rs and ru),('Q_guard',ordinary,stable and unique)]:
  keys[arm]=k if condition else ref['full' if arm=='Q_guard' else 'no_missing']
  active[arm]=int(condition)
 return keys,{'pool':[x.rank[ordinary]] if stable and unique else [],'active':active,'checks':info}
if __name__=='__main__':
 verify('freeze_AB.sha256')
 MODELS=train_nested();run_label('AB',decide,ARMS)
