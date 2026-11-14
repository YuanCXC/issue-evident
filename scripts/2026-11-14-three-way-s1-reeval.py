# -*- coding: utf-8 -*-
"""三组统一 S1 口径重评：外部基线 / beta 最佳 / 本项目 src（只读、零模型、零重跑）"""
from __future__ import annotations
import gzip, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from src.evaluation import gold as G
from src.evaluation import ranking as R
from src.data.issues import lite_ids
BETA = Path('E:/Code_Personal/Subject/evident-beta')
RUNS = BETA / 'data/外部资源/baselines/runs'
OUT = ROOT / 'runs/baselines/20261114-three-way-s1-reeval'
OUT.mkdir(parents=True, exist_ok=True)
KS = list(R.KS)
NL = chr(10)
EXTERNAL = [
 ('ext-bm25','lite300-bm25-20261025b'),
 ('ext-agentless','lite300-agentless-20261025f'),
 ('ext-cosil-26f','lite300-cosil-20261026f'),
 ('ext-cosil-28','lite300-cosil-20261028'),
 ('ext-cosil-28b','lite300-cosil-20261028b'),
 ('ext-graphlocator','lite300-graphlocator-20261029'),
 ('ext-orcaloca','lite300-orcaloca-20261027'),
 ('ext-sweadept-27','lite300-sweadept-20261027'),
 ('ext-sweadept-28','lite300-sweadept-20261028'),
]
BETA_BEST_REL = 'exp/results/benchmark/iteration42-lite-span-report/results.jsonl'
INT2 = ROOT / 'runs/locator/20261114T1530-p1-int2'
def load_jsonl(path):
 out = {}
 for line in Path(path).open(encoding='utf-8'):
  line = line.strip()
  if not line: continue
  try: d = json.loads(line)
  except Exception: continue
  iid = d.get('iid') or d.get('instance_id')
  if iid: out[iid] = d
 return out
def external_preds(run_dir):
 cdir = RUNS / run_dir / 'combined-lite300'
 ex = json.loads((cdir/'execution.json').read_text(encoding='utf-8'))
 preds, completed = {}, {}
 for rec in ex:
  iid = rec.get('instance_id')
  if not iid: continue
  completed[iid] = rec.get('status') == 'completed'
  art = rec.get('artifact_source')
  if not art or not (BETA/art).exists():
   preds[iid] = []
   continue
  try:
   with gzip.open(BETA/art,'rt',encoding='utf-8') as f: o = json.load(f)
   fs = ((o.get('result') or {}).get('rankings') or {}).get('functions') or []
  except Exception: fs = []
  seen, p = set(), []
  for x in fs:
   k = (x.get('path'), x.get('symbol'))
   if k[0] and k[1] and k not in seen: seen.add(k); p.append(k)
  preds[iid] = p
 return preds, completed
def beta_preds(rel):
 rows = load_jsonl(BETA/rel)
 out = {}
 for iid,d in rows.items():
  fs = (d.get('rankings') or {}).get('functions') or []
  seen,p = set(),[]
  for x in fs:
   k = (x.get('path'), x.get('symbol'))
   if k[0] and k[1] and k not in seen: seen.add(k); p.append(k)
  out[iid] = p
 return out
def main():
 iids = sorted(lite_ids())
 gm = G.load_gold(iids=iids)
 gold_total = sum(len(gm[i].targets) for i in iids if i in gm)
 n_evaluable = sum(1 for i in iids if i in gm and gm[i].targets)
 print('Lite300=%d gold_total=%d evaluable=%d' % (len(iids),gold_total,n_evaluable))
 arms = {}
 for name,d in EXTERNAL:
  preds,comp = external_preds(d)
  arms[name] = dict(preds=preds, completed=comp, group='external', source=d,
                   n_completed=sum(1 for i in iids if comp.get(i)))
  print('  %-20s completed=%3d' % (name, arms[name]['n_completed']))
 bp = beta_preds(BETA_BEST_REL)
 arms['beta-best-span'] = dict(preds=bp, completed={i:True for i in bp}, group='beta-self',
                              source=BETA_BEST_REL, n_completed=sum(1 for i in iids if i in bp))
 rows = load_jsonl(INT2/'rows.jsonl')
 details = load_jsonl(INT2/'details.jsonl')
 arms['src-model-P1'] = dict(preds={i:[tuple(p) for p in (rows[i].get('pred') or [])] for i in iids if i in rows},
                            completed={i:True for i in rows}, group='src', source='int2/rows.jsonl',
                            n_completed=sum(1 for i in iids if i in rows))
 arms['src-zerocall-P1'] = dict(preds={i:[tuple(k) for k in ((details[i].get('interim') or {}).get('candidate_keys') or [])[:10]] for i in iids if i in details},
                               completed={i:True for i in details}, group='src', source='int2/details.jsonl',
                               n_completed=sum(1 for i in iids if i in details))
 result = dict(meta=dict(source='three-way S1 re-eval (read-only, no model, no rerun)',
  beta_root=str(BETA), gold_key=G.GOLD_KEY, lite_iids=len(iids), gold_total=gold_total,
  n_evaluable=n_evaluable, n_non_evaluable=len(iids)-n_evaluable, ks=KS,
  micro_denominator=gold_total, hit_denominator=n_evaluable,
  main_policy='全体300题分母；未完成/无预测记空预测，不缩小分母（消除completion-only偏置）',
  external_pred_field='online.json.gz -> result.rankings.functions (全仓函数序)',
  beta_pred_field='results.jsonl -> rankings.functions (候选池内排名)',
  beta_best_choice='iteration42-lite-span-report，上一轮S1口径K=10=0.5000为beta自研最高',
  universe_caveat='外部是全仓数千函数序，beta/src是数十候选池排名；都取前K个(path,qname)，候选宇宙不同，不作因果归因',
  no_mixing='beta v3成绩不进本表；只读引用、未复制；指标不混算'), arms={})
 def eval_arm(arm, only_completed=False):
  preds,comp = arm['preds'], arm['completed']
  subset = [i for i in iids if (not only_completed or comp.get(i))]
  denom_gold = sum(len(gm[i].targets) for i in subset if i in gm)
  denom_eval = sum(1 for i in subset if i in gm and gm[i].targets)
  micro={k:0 for k in KS}; hit_tasks={k:0 for k in KS}
  mrr_full_sum=0.0; map_sum={k:0.0 for k in KS}; mrr_sum={k:0.0 for k in KS}; ndcg_sum={k:0.0 for k in KS}
  n_eval=0
  for iid in subset:
   gt=gm.get(iid); targets=list(gt.targets) if gt else []
   pred=preds.get(iid,[]) if comp.get(iid,True) else []
   ev=R.evaluate_ranked(pred,targets,ks=KS,iid=iid)
   if targets:
    n_eval+=1
    for k in KS:
     micro[k]+=ev.per_k[k]['hits']
     if ev.per_k[k]['hit']: hit_tasks[k]+=1
     map_sum[k]+=ev.per_k[k]['ap']; mrr_sum[k]+=ev.per_k[k]['mrr']; ndcg_sum[k]+=ev.per_k[k]['ndcg']
    mrr_full_sum += ev.full.get('mrr_full') or 0.0
  return dict(n_tasks=len(subset), n_evaluable=n_eval,
   denom_gold=denom_gold, denom_eval=denom_eval,
   micro_recall={str(k):round(micro[k]/denom_gold,6) for k in KS},
   micro_hits={str(k):micro[k] for k in KS},
   hit_rate_294={str(k):round(hit_tasks[k]/denom_eval,6) for k in KS},
   map_294={str(k):round(map_sum[k]/denom_eval,6) for k in KS},
   mrr_at_k_294={str(k):round(mrr_sum[k]/denom_eval,6) for k in KS},
   ndcg_at_k_294={str(k):round(ndcg_sum[k]/denom_eval,6) for k in KS},
   mrr_full_294=round(mrr_full_sum/denom_eval,6))
 for name,arm in arms.items():
  a=dict(group=arm['group'], source=arm['source'], n_completed=arm['n_completed'])
  a['all_300']=eval_arm(arm,False); a['completed_only']=eval_arm(arm,True)
  result['arms'][name]=a
  print('  %-20s [%s] K6=%.4f K10=%.4f K20=%.4f MRRfull=%.4f | compOnlyK10=%.4f' % (
   name, arm['group'], a['all_300']['micro_recall']['6'], a['all_300']['micro_recall']['10'],
   a['all_300']['micro_recall']['20'], a['all_300']['mrr_full_294'], a['completed_only']['micro_recall']['10']))
 z=result['arms']['src-zerocall-P1']['all_300']['micro_hits']['10']
 print(chr(10)+'锚点 src-zerocall-P1 K=10 = %d/372 %s' % (z,'PASS' if z==144 else 'FAIL'))
 (OUT/'three-way-reeval.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
 lines=['# 三组统一 S1 口径重评：外部基线 / beta 最佳 / 本项目 src','',
  'gold_total=%d  evaluable=%d  Micro=372  Hit=294  K=%s' % (gold_total,n_evaluable,KS),'','主表=全体300题分母（未完成记空预测，消除completion-only偏置）。',
  '只读引用、未复制；外部v3成绩不进本表；零模型、零重跑。','',
  '## Micro Recall（分母372，全体300题）','',
  '| 组 | 臂 | 完成 | K=1 | K=3 | K=5 | K=6 | K=8 | K=10 | K=20 |','|---|---|---|---|---|---|---|---|---|---|']
 for name,a in result['arms'].items():
  m=a['all_300']['micro_recall']
  lines.append('| %s | %s | %d | %s |' % (a['group'],name,a['n_completed'],' | '.join('%.4f' % m[str(k)] for k in KS)))
 lines.extend(['','## MRR full（分母294）与完成偏置','',
  '| 组 | 臂 | MRR full | 全体K=10 | 仅完成K=10 | 完成偏置 |','|---|---|---|---|---|---|'])
 for name,a in result['arms'].items():
  allk=a['all_300']['micro_recall']['10']; ck=a['completed_only']['micro_recall']['10']
  lines.append('| %s | %s | %.4f | %.4f | %.4f | %+.4f |' % (a['group'],name,a['all_300']['mrr_full_294'],allk,ck,ck-allk))
 lines.extend(['','## 边界','',
  '外部 rankings.functions 是全仓数千函数序（ranking_scope=predicted），','beta 自研与 src 是数十候选池内排名；都取前 K 个 (path,qname)，',
  '但候选宇宙不同，本表只作同 gold/同分母比分，不作因果归因。',''])
 (OUT/'three-way-reeval.txt').write_text(NL.join(lines)+NL,encoding='utf-8')
 print('写出 three-way-reeval.json / .txt')
if __name__=='__main__': main()