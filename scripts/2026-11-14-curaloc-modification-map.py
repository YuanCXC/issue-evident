# -*- coding: utf-8 -*-
"""改造导向映射：以 M4/M4F 同框架为底座，逐项给出改造点/对照臂/判据。"""
from __future__ import annotations
import json
from pathlib import Path
ROOT = Path('E:/Code_Personal/Subject/evident')
OUT = ROOT/'runs/early-probes/009-mechanism-library/20261114-curaloc-stage-diff'
OUT.mkdir(parents=True, exist_ok=True)
NL = chr(10)
rows = [
 dict(stage='S1 文件与符号入口',
  inherit='M4 的 F=10 首现文件 + by_file[:3] 紧凑描述（§17.11：暂不整体重写，保持入口一致以隔离机制贡献）',
  modify='**不改造**。原样继承 M4/M4F 入口',
  control='无（入口恒定）',
  criterion='所有臂共用同一 iid 列表与同一入口产物；入口差异为 0',
  note='这与「1:1 复现 CuraLoc 三视角投票」无关：三视角权重未公开，且不属于本次改造对象'),
 dict(stage='S2 单次规划 RouteMap',
  inherit='M4 的 plan()：一次 LLM 产出 start_symbol + relation + edit_hypothesis',
  modify='**不改造规划本身**；沿用 M4FPlanner.run_world_fixed_plan 用外部固定 plan 跑消融，避免两臂从不同规划开始',
  control='固定 plan 跨所有臂复用（已有实现）',
  criterion='plan 逐字节一致；仅第二次调用的输入允许变化',
  note='§17.16 已有裁定：A2 与 A0/A1 动作相同即停止；不在规划层找贡献'),
 dict(stage='S3 源码选择 / 证据成组',
  inherit='M4F 的 read_evidence()：起始符号优先 + execute 顺序，读 max_bodies=5、每函数 body_max_lines=60',
  modify='**本轮唯一改造对象**：把「按 execute 顺序取前 5 个」换成「可执行的关联证据选择规则」——对竞争候选明确在哪项行为解释上存在分歧，再选能检验该分歧的源码；关联证据成组，避免只见入口不见实现 / 多候选重复展示公共上下文',
  control='§17.11 指定的四个等预算对照：① 简单回填（原序取前 N）② 按相关性装包 ③ 扩大上下文 ④ M4Fsig（同序同数但只给签名，隔离源码内容净贡献）',
  criterion='所有臂 token 预算、调用数、入口、最终排序规则冻结；只变「送入第二次调用的源码集合」',
  note='M4Fsig 是用户 2026-11-09 指定的最重要消融臂；m4f_ablation.py 已实现「只改第2次调用看到什么」范式'),
 dict(stage='S4 证据产出与排序分离',
  inherit='M4F 的 judge()：第二次 LLM 输出 support/counter/unknown + order',
  modify='**测量方式改造**：分别记录 S2 候选覆盖 / S3 实际可见源码覆盖 / 最终函数排序，区分「没找到 / 没展示 / 展示后判断失败」；证据产出与最终排序分开统计（论文自认未分离，这是可主张空间）',
  control='沿用既有 trace（§17.25 落盘链路）+ judgment_dist 统计',
  criterion='三类覆盖各自独立落盘；不把「可见覆盖提高」直接当「排序改善」',
  note='§17.11 第3/4条；M4F 现有读数 recall 三臂全同，正说明必须拆开测'),
 dict(stage='S5 最终定位',
  inherit='M4F 的「模型 order 在前 + M4 原子序补齐」；用户裁定必须保留大模型结合源码的语义排序',
  modify='**不改造**；用统一模型 / 提示 / 输出规则测量证据组织本身的贡献',
  control='统一 judge prompt 与 max_tokens=900 跨所有臂复用',
  criterion='主指标顺序：函数召回@10 → NDCG@10 → 文件 MRR → 多函数完整覆盖@10 → 调用/词元/时间；仅中间覆盖提高不算有效',
  note='§17.11 第2/4条：3 次调用不表述为满足 1–2 次目标；调用压缩另行说明'),
]
controls = [
 dict(name='A 简单回填', what='原 execute 顺序取前 N 个函数体（M4F 现状）', isolates='基线'),
 dict(name='B 按相关性装包', what='按与 issue/编辑假设的相关性重排后取前 N', isolates='相关性装包'),
 dict(name='C 扩大上下文', what='同等总预算下放宽 body_max_lines / max_bodies 组合', isolates='单纯扩预算'),
 dict(name='D M4Fsig', what='同序同数、只把函数体换成签名', isolates='源码内容净贡献'),
 dict(name='E 拟改造规则', what='按行为解释分歧成组选择关联证据', isolates='新增机制（研究贡献）'),
]
result = dict(
 meta=dict(source='改造导向映射（零成本、只读、不改 src、不跑模型）',
  ruling='§17.11：以 CuraLoc 为改造底座、不能原样照搬；入口暂不整体重写、保持入口一致以隔离机制贡献',
  ruling2='§17.16：直接在将被改造的底座上测量，消除「原系统失败频率外推到 CuraLoc」的外部效度缺陷',
  ruling3='§17.14：机制库路线 = 提取核心机制、可独立运行/组合/消融，不要求复现完整论文；F2=只提取一部分思想在统一框架验证',
  base='本工作区 M4/M4F（P1/F2 统一框架）即合法底座；1:1 忠实复现只是可选的对照价值，不是前置',
  not_a_prereq='§17.11 第1条要求的是「逐阶段差异表 + 分开记录对照价值与研究贡献」，未要求先 1:1 复现',
  this_round='仅立项映射，未启动复现/API/新实验，未确认创新性（§17.11 第5条）'),
 stages=rows, controls=controls,
 why_same_framework=[
  '跨实现 1:1 复现会引入 capsule 表示、RouteMap 解析、三视角权重、F/T/L/B 预算、模型/提示差异等污染项（§17.17.10 已列复现偏差污染三臂对比）',
  '同框架内只改一个变量，冻结其余，才能把差值归因到「证据选择规则」',
  '§17.16 明确：直接在将被改造的底座上测量，读出的 N 就是目标的 N',
  'M4Fsig 既有消融已示范「只改第2次调用看到什么」的隔离方式',
 ],
)
(OUT/'modification-map.json').write_text(json.dumps(result,ensure_ascii=False,indent=1),encoding='utf-8')
lines=['# 改造导向映射：M4/M4F 同框架底座 → 改造点 / 对照臂 / 判据','',
 '依据 §17.11（改造底座、不能原样照搬、入口暂不整体重写）、§17.16（直接在被改造底座上测量）、',
 '§17.14（机制库路线，不要求复现完整论文）。**1:1 忠实复现不是前置，只是可选的对照价值。**','',
 '| 阶段 | 继承（底座） | 改造对象 | 对照臂 | 判据 |','|---|---|---|---|---|']
for r in rows:
 lines.append('| %s | %s | %s | %s | %s |' % (r['stage'],r['inherit'],r['modify'],r['control'],r['criterion']))
lines.extend(['','## 等预算对照臂','',
 '| 臂 | 做什么 | 隔离什么 |','|---|---|---|'])
for c in controls:
 lines.append('| %s | %s | %s |' % (c['name'],c['what'],c['isolates']))
lines.extend(['','## 为什么同框架对照比跨实现复现更干净',''] + ['- '+x for x in result['why_same_framework']])
(OUT/'modification-map.md').write_text(NL.join(lines)+NL,encoding='utf-8')
print('写出 modification-map.json / .md（%d 阶段 %d 对照臂）' % (len(rows),len(controls)))