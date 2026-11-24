# -*- coding: utf-8 -*-
"""CuraLoc 原文 vs M4 vs M4F vs 拟改造方向：逐阶段差异表（只读、零实验）。"""
from __future__ import annotations
import json
from pathlib import Path
ROOT = Path('E:/Code_Personal/Subject/evident')
OUT = ROOT/'runs/early-probes/009-mechanism-library/20261114-curaloc-stage-diff'
OUT.mkdir(parents=True, exist_ok=True)
NL = chr(10)
# 每阶段：阶段名 / 原文 / M4 / M4F / 拟改造方向（§17.11 切入点） / 缺口
rows = [
 dict(stage='S1 问题理解 / 选文件',
  original='ownership / execution / enforcement 三视角投票，≤15 文件；发出行为+结构 capsule（非原始源码）',
  m4='全仓函数序首现 F=10 个文件，每文件 by_file[:3] 做紧凑描述（path/symbol/lines/in_file_rank/class/sig 截断110字符）',
  m4f='与 M4 完全相同（run_world 不改规划输入）',
  proposed='先保持入口一致以隔离机制贡献（§17.11 表格第1行）',
  gap='原文三视角投票权重未公开；M4 用 BM25 首现替代，非忠实'),
 dict(stage='S2 单次规划（RouteMap）',
  original='单次 LLM 输出 RouteMap=(Q,H,P)，元组=(起始符号 s_i, 动作 a_i ∈ {follow_called_by, follow_calls, expand_local, check_override}, 编辑假设 h_i)',
  m4='单次 LLM(max_tokens=400) 输出 start_symbol + relation ∈ {contain, import, none} + edit_hypothesis',
  m4f='与 M4 完全相同；另提供 run_world_fixed_plan 用外部固定 plan 跑消融（用户 2026-11-09 要求固定第一次规划）',
  proposed='RouteMap 联合指定起始符号/导航动作/编辑假设；对竞争候选明确「在哪项行为解释上存在分歧」，再选能检验该分歧的源码',
  gap='动作集不同：原文 4 路含 call/called_by/override，M4 仅 contain/import/none（库无调用边）；原文是 Q×H×P 多元组，M4 是单起点'),
 dict(stage='S3 确定性检索执行 / 源码选择',
  original='按 RouteMap 动作确定性取源码；预算 F=10 / T=3 / 源码窗口 L / 输入 token B；有 F/T 调参曲线；超预算保留完整前缀不回填',
  m4='execute(): push 起始符号 → contain 取同类兄弟[:t_expand=3] 或 import 猜模块文件取[:2] → idx 兜底 → all_functions 补齐到 max(budget*2,20)=20',
  m4f='同 M4 的 execute；之后 read_evidence(): 按「起始符号优先 + execute 顺序」读 max_bodies=5 个函数体，每函数 body_max_lines=60',
  proposed='研究关联证据的成组选择，避免「只见入口、不见实际实现」或多个候选反复展示相同公共上下文；固定预算下优先保留有判别作用的关联证据',
  gap='原文有 L/B 预算与前缀裁剪规则且未公开具体值；M4 无源码读取、M4F 读 5 个×60 行是框架扩展；原文「未选入 S3」混合两层，附录 H.3 分层未读到'),
 dict(stage='S4 源码检查 / 证据产出',
  original='模型检查送入的源码，产出用于排序的证据；论文自述 67.2% 对照 measures source inspection and the additional ranking decision together（未分离）',
  m4='**无**：rank() 只用编辑假设词面重合 + 起始符号优先 + s0_rank 做确定性打分，不读函数体、不产生判断',
  m4f='judge(): 第二次 LLM(max_tokens=900) 输入 issue+编辑假设+已读函数体(带F编号)+候选C编号，输出 judgments(support/counter/unknown+evidence) 与 order',
  proposed='把「证据产出」与「最终排序」拆开测量；先分别测 S2 候选覆盖、S3 实际可见源码覆盖、最终函数排序，区分「没找到/没展示/展示后判断失败」',
  gap='§17.25 实测：M4 293 条记录全是 signature_of，read_function 2401字符 vs signature_of 94字符（信息量约4%），故 CuraLoc 的源码检查在本框架下未发生；M4F 的 judgment_dist unknown=44/counter=11/support=3'),
 dict(stage='S5 最终定位 / 排序',
  original='单次 LLM 结合 Issue 与源码输出排序前 10；共 3 次模型调用（S1/S2/S3 各一次）',
  m4='确定性 rank() 出 top-10；全文 1 次模型调用（仅规划）',
  m4f='模型 order 在前、其余按 M4 原子序补齐到 budget=10；全文 2 次模型调用（规划+判断）；judge 失败显式退回 M4 确定性排序',
  proposed='**必须保留大模型结合源码的语义排序**（用户裁定）；用统一模型、提示与输出规则测量证据组织本身的贡献',
  gap='原文 3 次调用，M4 1 次、M4F 2 次；§17.11 第2条明确 3 次调用不能说成已满足 1–2 次目标，调用压缩须另行说明'),
]
result = dict(
 meta=dict(source='CuraLoc 原文(工作区全文核对记录) vs experiments/009 M4/M4F 实现逐阶段差异（只读、零模型、零重跑）',
  original_sources=['docs/design/2026-11-07-文献档案.md L98-103',
    'docs/design/2026-11-07-候选晋级方向研究记录.md §17.10/§17.11/§17.17.10/§17.25',
    'docs/design/2026-11-09-决策点文献核对.md §1-§5'],
  code_sources=['experiments/009-mechanism-library/code/m4_curaloc.py',
    'experiments/009-mechanism-library/code/m4f_curaloc_body.py'],
  fidelity='M4 与 M4F 均为 P1 / F2 机制适配，非忠实复现',
  public_impl='§17.17.10 核实 CuraLoc 无公开实现（arXiv 仅 PDF/HTML/TeX，无代码链接）',
  boundaries=['§17.25 模型噪声底 13–20%，<10 题对比不足以下结论',
    '98.4% 有四个前提，不得读作「排序不是瓶颈」',
    '93.9% 混合「未进候选集」与「候选内未读」两层，分层在附录 H.3，本次未读到',
    '论文自认证据产出与排序未分离；这是可主张空间，不是已确认创新'],
 ),
 stages=rows,
 cost_and_protocol=dict(
  frozen_by_user='模型、总输入/输出词元预算、调用上限、文件入口、最终排序规则（§17.11 第2条）',
  main_metrics_order='函数召回率@10、函数 NDCG@10、文件 MRR、多函数任务完整覆盖率@10，最后报告调用/词元/时间（§17.11 第4条）',
  three_measurements='S2 候选覆盖 / S3 实际可见源码覆盖 / 最终函数排序 分开测（§17.11 第3条）',
  not_this_round='未启动复现、API 调用或新实验，未确认创新性（§17.11 第5条）',
  faithful_base_cost='高（三阶段 + capsule 表示 + RouteMap 解析）；复现偏差会直接污染三臂对比（§17.17.10）',
  baseline_available='M4 40题冒烟(n=40,P1,F2) / M4F 12题x2(n=12,repeats=2) / M4F ablation 12题x2 / M1 40题对照',
 ),
)
(OUT/'stage-diff.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
# 人读表
lines=['# CuraLoc 逐阶段差异表：原文 / M4 / M4F / 拟改造方向','',
 '只读产物，零模型、零重跑。M4/M4F 均为 P1 / F2 机制适配，非忠实复现；',
 'CuraLoc 无公开实现（§17.17.10），忠实底座须按论文复现，成本高。','',
 '| 阶段 | 原文 | M4 | M4F | 拟改造方向 | 缺口 |','|---|---|---|---|---|---|']
for r in rows:
 lines.append('| %s | %s | %s | %s | %s | %s |' % (r['stage'],r['original'],r['m4'],r['m4f'],r['proposed'],r['gap']))
lines.extend(['','## 边界',''] + ['- '+b for b in result['meta']['boundaries']])
lines.extend(['','## 成本与口径',''] + ['- %s: %s' % (k,v) for k,v in result['cost_and_protocol'].items()])
(OUT/'stage-diff.md').write_text(NL.join(lines)+NL,encoding='utf-8')
print('写出 stage-diff.json / stage-diff.md（%d 阶段）' % len(rows))