# -*- coding: utf-8 -*-
"""冻结正式批次题单（跑前生成，不随结果调整）。"""
import json, sys
from pathlib import Path
HERE = Path(r'E:/Code_Personal/Subject/evident/experiments/009-mechanism-library/code')
sys.path.insert(0, str(HERE))
import pool as P0, evaluate as E
ROOT = Path(r'E:/Code_Personal/Subject/evident')
OUT = ROOT/'runs/early-probes/009-mechanism-library/20261115T0032-five-arms-batch54'
OUT.mkdir(parents=True, exist_ok=True)
gold = E.load_gold(P0.lite_ids())
by_repo = {}
for iid in sorted(gold): by_repo.setdefault(iid.split('__')[0], []).append(iid)
out, i = [], 0
while len(out) < 54:
 moved = False
 for repo in sorted(by_repo, key=lambda r: -len(by_repo[r])):
  if i < len(by_repo[repo]) and len(out) < 54: out.append(by_repo[repo][i]); moved = True
 if not moved: break
 i += 1
out = sorted(out)
meta = dict(batch='five-arms-batch54', n=54, repeats=1, arms=list('ABCDE'),
 fixed_plan=True, budget=10, gold_key='S1',
 prereg='docs/archive/2026-11-14-五臂等预算对照实验预注册.md',
 size_rationale='power.json: delta=0.05/sigma=0.13 -> n=54, power=0.80, alpha=0.05',
 frozen_before_run=True,
 note='smoke 的 2 题不在本批次外推范围内；批次题单跑前冻结，不随结果扩大')
(OUT/'batch-spec.json').write_text(json.dumps(dict(meta=meta, iids=out),ensure_ascii=False,indent=1),encoding='utf-8')
print('frozen %d iids' % len(out))
print('repos:', sorted({x.split('__')[0] for x in out}))
print('first5:', out[:5])