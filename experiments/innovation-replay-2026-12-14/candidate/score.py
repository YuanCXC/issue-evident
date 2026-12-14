"""Score sealed candidate-only predictions. Never needed by predictor."""
from pathlib import Path
import json,hashlib,itertools,math,collections,sys
def get(x):return {z['iid']:z for z in (json.loads(s) for s in x.read_text(encoding='utf8').splitlines())}
def pairp(a,b):
 n=a+b
 return min(1,2*sum(math.comb(n,i) for i in range(min(a,b)+1))/2**n) if n else None
def main():
 out=Path('results')
 pred=out/'predictions.jsonl'
 sha=hashlib.sha256(pred.read_bytes()).hexdigest()
 assert sha in (out/'predict.log').read_text()
 pp=get(pred); gg=get(Path('cache/runs/s3-function-locator/159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'))
 assert len(pp)==299 and set(pp)==set(gg)
 details=[]
 for iid,p in pp.items():
  gold=set(map(tuple,gg[iid]['targets']));base=list(map(tuple,p['base']))
  d=dict(iid=iid,split=p['split'],gold=sorted(gold),baseline=sorted(gold&set(base)),arms={})
  for family,arms in [('A',['full','abl','support']),('B',['full','abl','count','order'])]:
   f=p[family]; d['arms'][family]={}
   for key in arms:
    selected=base.copy()
    if 'full' in f:
     a=f[key]
     assert p['old']==list(base[p['seat']])
     selected[p['seat']]=tuple(a['key'])
     assert len(set(selected))==p['width'] and a['tokens']<=p['cost'] and a['srctokens']<=p['oldtokens'] and a['lines']<=p['oldlines']
    d['arms'][family][key]=sorted(gold&set(selected))
  details.append(d)
 (out/'scored.jsonl').write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in details),encoding='utf8')
 ans={'sha256_predictions':sha,'metrics':{}}
 for group,used in {'all':['design','discovery','audit'],'non_design':['discovery','audit'],'discovery':['discovery'],'audit':['audit'],'design':['design']}.items():
  rows=[a for a in details if a['split'] in used];iid=[a['iid'] for a in rows];N=len(rows)
  g=dict(n=N,targets=sum(len(x['gold']) for x in rows),baseline=sum(len(x['baseline']) for x in rows))
  ans['metrics'][group]=g
  def hits(xs):return sum(len(v) for v in xs)
  def comp(xs,ys):
   wp=[z['iid'] for z,v,w in zip(rows,xs,ys) if len(v)>len(w)];lp=[z['iid'] for z,v,w in zip(rows,xs,ys) if len(v)<len(w)]
   return dict(net=hits(xs)-hits(ys),wins=len(wp),losses=len(lp),wins_iid=wp,losses_iid=lp,paired_sign_two_sided=pairp(len(wp),len(lp)))
  for fam,arms in [('A',['full','abl','support']),('B',['full','abl','count','order'])]:
   estim=[pp[z][fam] for z in iid]
   eligible=[f for f in estim if 'full' in f]
   A={arm:[d['arms'][fam][arm] for d in rows] for arm in arms}
   g[fam]=dict(trigger=len(eligible),raw=sum(r.get('raw_file_n',0)>0 if fam=='A' else r.get('raw_n',0)>=2 for r in estim),scored={k:dict(hit=hits(xs),**comp(xs,[v['baseline'] for v in rows])) for k,xs in A.items()},versus={k:dict(different_decisions=sum(f['full']['key']!=f[k]['key'] for f in eligible),**comp(A['full'],A[k])) for k in arms[1:]})
  print(group, N,g['targets'],g['baseline'])
  for fam in 'AB':
   t=g[fam]
   print(fam,'raw',t['raw'],'trig',t['trigger'],{k:(v['hit'],v['wins'],v['losses']) for k,v in t['scored'].items()},'vs', {k:(v['different_decisions'],v['wins'],v['losses']) for k,v in t['versus'].items()})
 assert ans['metrics']['all']['targets']==321 and ans['metrics']['all']['baseline']==236
 (out/'summary.json').write_text(json.dumps(ans,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
if __name__=='__main__':main()

