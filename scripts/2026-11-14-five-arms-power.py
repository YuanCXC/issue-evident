# -*- coding: utf-8 -*-
"""五臂实验统计功效与批次规模（零成本、只读既有读数）。"""
import json, math, statistics as st
from pathlib import Path
ROOT = Path(r'E:/Code_Personal/Subject/evident')
OUT = ROOT/'runs/early-probes/009-mechanism-library/20261114-five-arms-power'
OUT.mkdir(parents=True, exist_ok=True)
m4f = json.loads((ROOT/'runs/early-probes/009-mechanism-library/20261109T1726-M4F-real/result.json').read_text(encoding='utf-8'))
per = m4f['per_task']
# 既有 M4F-real：M4/M4F/M4R 三臂 recall 全同、逐题差 0
def _rec(t, arm):
    v = t.get(arm)
    if isinstance(v, dict):
        r = v.get('recall')
        return float(r) if isinstance(r, (int, float)) else 0.0
    return 0.0
diffs = [_rec(t,'M4F') - _rec(t,'M4') for t in per]
z = 1.959963985 + 0.8416212336  # alpha=.05 two-sided + power=.80
sigma_lo, sigma_hi = 0.13, 0.20   # §17.25.3 实测单题翻转率 13%-20%
rows = []
for delta in (0.02,0.03,0.05,0.08,0.10,0.15):
 rec = {'delta': delta}
 for tag,s in (('lo',sigma_lo),('hi',sigma_hi)):
  rec['n_'+tag] = math.ceil(z*z*s*s/(delta*delta))
  rec['api_'+tag] = rec['n_'+tag]*6  # 1 规划+5 判断/题
 rows.append(rec)
result = dict(
 meta=dict(source='§17.25.3 噪声底 + M4F-real 12题x2 逐题读数（只读）',
  alpha=0.05, power=0.80, z=z,
  sigma_source='单题翻转率 13%-20%（temperature=0 仍不确定），作命中率差标准差的保守上界',
  formula='n = (z_{.975}+z_{.80})^2 * sigma^2 / delta^2',
  existing_effect='M4 40题净 +1/40 = 0.025；M4F 三臂 recall 全同（0.3636）→ 现有实现效应≈0',
  api_per_task='1 规划 + 5 判断 = 6 次',
  tpm='llm.py TPM 退避链 20+40+80+120+120=380s/次；实测 3-6k token/min',
  feasible_note='delta≈0.025 需 332-785 题 > Lite300 全量；故若 E 的真实效应仍在 2-3pp 档，本实验在 Lite300 上无功效，结果只能报效应量与 CI，不能宣称显著'),
 rows=rows,
 recommendation=dict(
  primary='先把 3 题 smoke 跑通，确认链路与 token/调用记账正确',
  batch='若 smoke 的 E-A 逐题差 |mean|>0.10，取 n=32（sigma=0.20 档 delta=0.10）作正式批次；否则按 n=54（delta=0.05,sigma=0.13）',
  full='全量 300 题仅在 E-A 观测效应 >=0.05 时启动；否则如实报告「效应小于噪声底，Lite300 无功效」',
  no_peek='批次规模在看到正式批次结果前冻结，不随结果扩大',
 ))
(OUT/'power.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
print('=== 功效与批次规模 ===')
for r in rows:
 print('  delta=%.2f  n=%d~%d 题  API=%d~%d 次' % (r['delta'],r['n_lo'],r['n_hi'],r['api_lo'],r['api_hi']))
print(chr(10)+'建议：'+json.dumps(result['recommendation'],ensure_ascii=False))
print('写出 power.json')