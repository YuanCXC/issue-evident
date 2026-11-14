# -*- coding: utf-8 -*-
"""换底座可行性诊断：把我们的 2x2 机制插到外部强/弱底座的全仓函数序上。"""
from __future__ import annotations
import gzip, json, sys
from pathlib import Path
ROOT = Path('E:/Code_Personal/Subject/evident')
sys.path.insert(0, str(ROOT))
from src.evaluation import gold as G
from src.data.issues import lite_ids
from src.index.file_index import is_test_path
BETA = Path('E:/Code_Personal/Subject/evident-beta')
RUNS = BETA/'data/外部资源/baselines/runs'
OUT = ROOT/'runs/baselines/20261114-stronger-base-diagnosis'
OUT.mkdir(parents=True, exist_ok=True)
KS = (1,3,5,6,8,10,20)
NL = chr(10)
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
   fs=((o.get('result') or {}).get('rankings') or {}).get('functions') or []
   seen,p=set(),[]
   for x in fs:
    k=(x.get('path'),x.get('symbol'))
    if k[0] and k[1] and k not in seen: seen.add(k); p.append(k)
   out[iid]=p
  except Exception: pass
 return out
def window_w2(pred, n=15):
 files,seen=[],set()
 for path,_ in pred:
  if path in seen: continue
  seen.add(path); files.append(path)
  if len(files)>=n: break
 return set(files)
def apply_variant(pred, variant):
 if variant=='A_raw':
  return pred
 if variant=='C_drop_test':
  return [k for k in pred if not is_test_path(k[0])]
 if variant=='B_w2_global_notest':
  w=window_w2(pred); return [k for k in pred if k[0] in w and not is_test_path(k[0])]
 if variant=='B_w2_global_keep':
  w=window_w2(pred); return [k for k in pred if k[0] in w]
 if variant=='B_w2_block_notest':
  w=window_w2(pred)
  by={}
  for k in pred:
   if k[0] in w and not is_test_path(k[0]): by.setdefault(k[0],[]).append(k)
  out=[]
  for f in [p for p in dict.fromkeys(k[0] for k in pred) if p in w]:
   out.extend(by.get(f,[]))
  return out
 if variant=='D_block_raw':
  by={}
  for k in pred: by.setdefault(k[0],[]).append(k)
  out=[]
  for f in dict.fromkeys(k[0] for k in pred): out.extend(by[f])
  return out
 raise ValueError(variant)
VARIANTS=['A_raw','C_drop_test','B_w2_global_notest','B_w2_global_keep','B_w2_block_notest','D_block_raw']
def main():
 iids=sorted(lite_ids()); gm=G.load_gold(iids=iids)
 gold_total=sum(len(gm[i].targets) for i in iids if i in gm)
 print('gold_total=%d' % gold_total)
 bases={'sweadept-28':ext_preds('lite300-sweadept-20261028'),
        'cosil-28b':ext_preds('lite300-cosil-20261028b'),
        'agentless':ext_preds('lite300-agentless-20261025f'),
        'bm25':ext_preds('lite300-bm25-20261025b')}
 result=dict(meta=dict(source='stronger-base 2x2 mechanism diagnosis (zero model, read-only)',
  gold_total=gold_total, ks=list(KS),
  note='外部 rankings.functions 是全仓全局函数序；本脚本在其上模拟 W2 窗口/剔测试/块序，量化机制是否仍有效'),
  bases={})
 for bname,preds in bases.items():
  col={}
  for v in VARIANTS:
   micro={k:0 for k in KS}
   for iid in iids:
    gt=gm.get(iid); t=set(gt.targets) if gt else set()
    if not t: continue
    p=apply_variant(preds.get(iid,[]),v)
    for k in KS: micro[k]+=len(t & set(p[:k]))
   col[v]={str(k):round(micro[k]/gold_total,6) for k in KS}
  result['bases'][bname]=col
  print(chr(10)+'=== %s ===' % bname)
  for v in VARIANTS:
   c=col[v]
   print('  %-22s K6=%.4f K10=%.4f K20=%.4f' % (v,c['6'],c['10'],c['20']))
 # 派生结论：window 损失 / drop_test 增益 / block 损失
 summary={}
 for bname,col in result['bases'].items():
  a=col['A_raw']; c=col['C_drop_test']; bg=col['B_w2_global_notest']; bb=col['B_w2_block_notest']; d=col['D_block_raw']
  summary[bname]=dict(
   window_loss_k10=round(a['10']-bg['10'],6),
   drop_test_gain_k10=round(c['10']-a['10'],6),
   block_vs_global_in_window_k10=round(bg['10']-bb['10'],6),
   global_order_gain_k10=round(a['10']-d['10'],6),
   note='window_loss>0 说明套 W2 会丢分；drop_test_gain≈0 说明剔测试在全局序上失效；global_order_gain≈0 说明读序解耦失效')
 result['summary']=summary
 (OUT/'diagnosis.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
 print(chr(10)+'=== 派生结论（K=10）===')
 for b,s in summary.items():
  print('  %-14s window_loss=%+.4f drop_test_gain=%+.4f block_loss=%+.4f global_order_gain=%+.4f' % (
   b,s['window_loss_k10'],s['drop_test_gain_k10'],s['block_vs_global_in_window_k10'],s['global_order_gain_k10']))
 print('写出 diagnosis.json')
if __name__=='__main__': main()