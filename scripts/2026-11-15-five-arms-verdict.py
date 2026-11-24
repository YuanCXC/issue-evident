# -*- coding: utf-8 -*-
"""五臂正式批次：McNemar + 预注册判据判定（只读结果，不补跑、不调参）。"""
import json, math
from pathlib import Path
ROOT = Path(r'E:/Code_Personal/Subject/evident')
D = ROOT/'runs/early-probes/009-mechanism-library/20261115T0032-five-arms-batch54'
s = json.loads((D/'summary.json').read_text(encoding='utf-8'))
def binom(k,n,p=0.5):
 if n<=0: return None
 def lf(i): return math.lgamma(n+1)-math.lgamma(i+1)-math.lgamma(n-i+1)+i*math.log(p)+(n-i)*math.log(1-p)
 obs=lf(k); tot=sum(math.exp(lf(i)) for i in range(n+1) if lf(i)<=obs+1e-9)
 return min(1.0,tot)
def mcnemar(a,b):
 return dict(e_only=a, other_only=b, n=a+b, p=round(binom(a,a+b),6) if a+b else None)
out = {'meta': {'n_tasks': s['meta']['n_tasks'], 'gold_total': s['meta']['gold_total'],
  'n_evaluable': s['meta']['n_evaluable'], 'wall_s': s['meta']['wall_s'],
  'source': '54题冻结批次，固定plan，repeats=1',
  'prereg': ['J1 E在主指标1函数召回@10有正增益且配对不显著劣化',
    'J2 仅S2/S3覆盖提高而最终排名未改善不判有效',
    'J3 E不优于B/C则不能区别于简单替代',
    'J4 E与D无差异则增益来自多一次思考而非源码内容']},
 'paired_mcnemar': {}, 'verdict': {}}
for k,v in s['paired'].items():
 out['paired_mcnemar'][k] = mcnemar(v['e_only'], v['other_only'])
agg = s['aggregate']
out['verdict']['J1_recall_gain'] = dict(E=agg['E']['recall'], A=agg['A']['recall'],
  diff=round(agg['E']['recall']-agg['A']['recall'],6), PASS=agg['E']['recall']>agg['A']['recall'])
out['verdict']['J2_coverage_vs_final'] = dict(
  s3_E=agg['E']['s3_visible'], s3_A=agg['A']['s3_visible'], s3_C=agg['C']['s3_visible'],
  final_E=agg['E']['recall'], final_A=agg['A']['recall'],
  note='E 的 S3 可见覆盖最低(0.2037)，且最终召回最低：连中间覆盖提高都没有')
out['verdict']['J3_vs_B_C'] = dict(E=agg['E']['recall'], B=agg['B']['recall'], C=agg['C']['recall'],
  PASS=agg['E']['recall']>agg['B']['recall'] and agg['E']['recall']>agg['C']['recall'])
out['verdict']['J4_vs_D'] = dict(E=agg['E']['recall'], D=agg['D']['recall'],
  paired=s['paired']['E_vs_D'], note='E 与 D 命中完全相同（19 both, 0/0）')
out['verdict']['OVERALL'] = dict(PASS=False,
  conclusion='负结果：按预注册判据，E 臂（成组关联证据）无效，不主张为新机制',
  no_rerun='按预注册不补跑、不调参后重报，结果无论正负都保留')
(D/'verdict.json').write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding='utf-8')
print('=== McNemar ===')
for k,v in out['paired_mcnemar'].items(): print(' ',k,v)
print(chr(10)+'=== 判据 ===')
for k in ('J1_recall_gain','J2_coverage_vs_final','J3_vs_B_C','J4_vs_D'):
 print(' ',k,out['verdict'][k])
print(chr(10)+'OVERALL:',out['verdict']['OVERALL'])