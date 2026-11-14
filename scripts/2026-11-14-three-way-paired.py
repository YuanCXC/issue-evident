# -*- coding: utf-8 -*-
"""三组逐题配对 + McNemar（K=10，命中至少一个 gold，n=294）。"""
from __future__ import annotations
import gzip, json, math, sys
from pathlib import Path
ROOT = Path('E:/Code_Personal/Subject/evident')
sys.path.insert(0, str(ROOT))
from src.evaluation import gold as G
from src.data.issues import lite_ids
BETA = Path('E:/Code_Personal/Subject/evident-beta')
RUNS = BETA/'data/外部资源/baselines/runs'
OUT = ROOT/'runs/baselines/20261114-three-way-s1-reeval'
NL = chr(10)
def load_jsonl(p):
 out={}
 for l in Path(p).open(encoding='utf-8'):
  l=l.strip()
  if not l: continue
  try: d=json.loads(l)
  except Exception: continue
  iid=d.get('iid') or d.get('instance_id')
  if iid: out[iid]=d
 return out
def keys(fs):
 seen,p=set(),[]
 for x in fs:
  k=(x.get('path'),x.get('symbol'))
  if k[0] and k[1] and k not in seen: seen.add(k); p.append(k)
 return p
def ext_preds(run):
 ex=json.loads((RUNS/run/'combined-lite300'/'execution.json').read_text(encoding='utf-8'))
 out={}
 for r in ex:
  iid=r.get('instance_id'); art=r.get('artifact_source')
  if not iid: continue
  out[iid]=[]
  if r.get('status')!='completed' or not art or not (BETA/art).exists(): continue
  try:
   with gzip.open(BETA/art,'rt',encoding='utf-8') as f: o=json.load(f)
   out[iid]=keys(((o.get('result') or {}).get('rankings') or {}).get('functions') or [])
  except Exception: pass
 return out
def beta_preds(rel):
 rows=load_jsonl(BETA/rel); return {i:keys((d.get('rankings') or {}).get('functions') or []) for i,d in rows.items()}
def binom(k,n,p=0.5):
 if n<=0: return None
 def lf(i): return math.lgamma(n+1)-math.lgamma(i+1)-math.lgamma(n-i+1)+i*math.log(p)+(n-i)*math.log(1-p)
 obs=lf(k); tot=0.0
 for i in range(n+1):
  v=lf(i)
  if v<=obs+1e-9: tot+=math.exp(v)
 return min(1.0,tot)
def mcnemar(a,b):
 n=a+b; return dict(a_only=a,b_only=b,n_discordant=n,p_two_sided=round(binom(a,n),6) if n else None)
def main():
 iids=sorted(lite_ids()); gm=G.load_gold(iids=iids)
 n_eval=sum(1 for i in iids if i in gm and gm[i].targets)
 def hit(pred,iid):
  gt=gm.get(iid); t=set(gt.targets) if gt else set()
  return int(bool(t and bool(t & set(pred[:10])))) if t else None
 preds={}
 preds['ext-sweadept-28']=ext_preds('lite300-sweadept-20261028')
 preds['ext-cosil-28b']=ext_preds('lite300-cosil-20261028b')
 preds['ext-bm25']=ext_preds('lite300-bm25-20261025b')
 preds['beta-best-span']=beta_preds('exp/results/benchmark/iteration42-lite-span-report/results.jsonl')
 int2=ROOT/'runs/locator/20261114T1530-p1-int2'
 rows=load_jsonl(int2/'rows.jsonl'); det=load_jsonl(int2/'details.jsonl')
 preds['src-model-P1']={i:[tuple(p) for p in (rows[i].get('pred') or [])] for i in iids if i in rows}
 preds['src-zerocall-P1']={i:[tuple(k) for k in ((det[i].get('interim') or {}).get('candidate_keys') or [])[:10]] for i in iids if i in det}
 pairs=[('ext-sweadept-28','src-model-P1'),('ext-sweadept-28','src-zerocall-P1'),
        ('ext-sweadept-28','beta-best-span'),('beta-best-span','src-model-P1'),
        ('ext-cosil-28b','src-model-P1'),('ext-bm25','src-model-P1')]
 result=dict(meta=dict(source='three-way paired McNemar (K=10, hit>=1 gold, n=294)',
  n_evaluable=n_eval, note='未完成/无预测题的 k10_hit=0；m=0 的 6 题不参与'), comparisons={})
 per_task=[]
 for a,b in pairs:
  common=[i for i in iids if i in preds[a] and i in preds[b] and i in gm and gm[i].targets]
  ha={i:hit(preds[a][i],i) for i in common}; hb={i:hit(preds[b][i],i) for i in common}
  a_only=sum(1 for i in common if ha[i] and not hb[i])
  b_only=sum(1 for i in common if hb[i] and not ha[i])
  both=sum(1 for i in common if ha[i] and hb[i])
  ra=(a_only+both)/len(common); rb=(b_only+both)/len(common)
  result['comparisons'][a+'__vs__'+b]=dict(n_common=len(common),
   a_only=a_only,b_only=b_only,both=both,neither=len(common)-a_only-b_only-both,
   hit_rate_a=round(ra,6),hit_rate_b=round(rb,6),gap=round(ra-rb,6),
   mcnemar=mcnemar(a_only,b_only),
   union_hit_rate=round((a_only+b_only+both)/len(common),6))
  print('%-20s vs %-20s n=%d a=%3d b=%3d both=%3d p=%s' % (a,b,len(common),a_only,b_only,both,
   result['comparisons'][a+'__vs__'+b]['mcnemar']['p_two_sided']))
 # 逐题落盘（以最强外部为参照，各臂 k10_hit）
 for i in iids:
  if i not in gm or not gm[i].targets: continue
  rec=dict(iid=i)
  for name,p in preds.items(): rec[name]=hit(p.get(i,[]),i)
  per_task.append(rec)
 (OUT/'paired-mcnemar.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
 (OUT/'per_task.jsonl').write_text(NL.join(json.dumps(x,ensure_ascii=False) for x in per_task)+NL,encoding='utf-8')
 print('写出 paired-mcnemar.json / per_task.jsonl')
if __name__=='__main__': main()