# -*- coding: utf-8 -*-
"""M4/M4F 基线逐位复核 + CuraLoc 逐阶段差异表（零成本、只读、不跑模型）。"""
from __future__ import annotations
import json
from pathlib import Path
ROOT = Path('E:/Code_Personal/Subject/evident')
RUNS = ROOT/'runs/early-probes/009-mechanism-library'
OUT = ROOT/'runs/early-probes/009-mechanism-library/20261114-curaloc-stage-diff'
OUT.mkdir(parents=True, exist_ok=True)
NL = chr(10)
def load(p): return json.loads(Path(p).read_text(encoding='utf-8'))
m4 = load(RUNS/'20261109T1040-M4-p1-smoke/result.json')
m1 = load(RUNS/'20261109T1116-M1-p1-smoke/result.json')
m4f = load(RUNS/'20261109T1726-M4F-real/result.json')
abl = load(RUNS/'20261109T1823-M4F-ablation/result.json')
def r6(x): return round(x,6)
recheck = dict(
 meta=dict(source='M4/M1 40题冒烟 + M4F 12题x2 产物逐位复核（只读，无新实验）',
  gold_key=m4['gold_key'], note='README 数字与 result.json 对照；M4F 是 n=12 repeats=2，不是 40 题'),
 m4_smoke=dict(n=m4['n'], wall_s=m4['wall_s'], tier=m4['tier'], fidelity=m4['mech_info']['fidelity'],
  params=m4['mech_info']['params'], kept=m4['mech_info']['kept'], dropped=m4['mech_info']['dropped'],
  aggregate=m4['aggregate'], baseline=m4['baseline'], cost=m4['cost'],
  cost_per_task={k:round(v/m4['n'],3) for k,v in m4['cost'].items()},
  migrate=m4['migrate'], plan_fail=m4['plan_fail']),
 m1_smoke=dict(n=m1['n'], aggregate=m1['aggregate'], baseline=m1['baseline'],
  cost_per_task={k:round(v/m1['n'],3) for k,v in m1['cost'].items()}, migrate=m1['migrate']),
 m4f_real=dict(n=m4f['n'], repeats=m4f['repeats'], aggregate=m4f['aggregate'],
  verdict=m4f['verdict'], j1_diff=m4f['j1_diff'], noise_within_m4=m4f['noise_within_m4'],
  noise_m4_vs_m4r=m4f['noise_m4_vs_m4r'], judgment_dist=m4f['judgment_dist']),
 m4f_ablation=dict(n=abl['n'], repeats=abl['repeats'], aggregate=abl['aggregate'],
  verdict=abl['verdict'], judgment_B=abl['judgment_B'], judgment_S=abl['judgment_S']),
 readme_check=dict(
  m4_recall_10=dict(readme=0.3632, actual=r6(m4['aggregate']['recall@10']),
                    match=abs(0.3632-m4['aggregate']['recall@10'])<0.0001),
  m4_ndcg_10=dict(readme=0.2082, actual=r6(m4['aggregate']['ndcg@10']),
                  match=abs(0.2082-m4['aggregate']['ndcg@10'])<0.0001),
  m4_file_mrr=dict(readme=0.4380, actual=r6(m4['aggregate']['file_mrr']),
                   match=abs(0.4380-m4['aggregate']['file_mrr'])<0.0001),
  m4_tokens_per_task=dict(readme=3909, actual=round(m4['cost']['total_tokens_est']/m4['n']),
                          match=round(m4['cost']['total_tokens_est']/m4['n'])==3909),
  m4_migrate=dict(readme='1/0', actual=[len(m4['migrate']['recovered']),len(m4['migrate']['degraded'])],
                  match=len(m4['migrate']['recovered'])==1 and len(m4['migrate']['degraded'])==0),
  m1_recall_10=dict(readme=0.4060, actual=r6(m1['aggregate']['recall@10']),
                    match=abs(0.4060-m1['aggregate']['recall@10'])<0.0001),
  note='M4F 产物是 n=12 repeats=2，README 的 40 题表不含 M4F；上一轮把 M4F 说成 40 题基线不准确'),
)
(OUT/'baseline-recheck.json').write_text(json.dumps(recheck,ensure_ascii=False,indent=1),encoding='utf-8')
print('=== README 逐位复核 ===')
for k,v in recheck['readme_check'].items():
 if k=='note': print(' ',v); continue
 print('  %-22s readme=%s actual=%s %s' % (k, v['readme'], v['actual'], 'PASS' if v['match'] else 'FAIL'))
print(chr(10)+'=== M4 40题 ===')
print('  aggregate:',json.dumps(m4['aggregate'],ensure_ascii=False))
print('  baseline :',json.dumps(m4['baseline'],ensure_ascii=False))
print('  cost/task:',json.dumps(recheck['m4_smoke']['cost_per_task'],ensure_ascii=False))
print(chr(10)+'=== M4F 12题x2 三臂 ===')
for a,v in m4f['aggregate'].items(): print('  %-4s'%a,json.dumps(v,ensure_ascii=False))
print(chr(10)+'=== M4F ablation 三臂 ===')
for a,v in abl['aggregate'].items(): print('  %-4s'%a,json.dumps(v,ensure_ascii=False))
print(chr(10)+'写出 baseline-recheck.json')