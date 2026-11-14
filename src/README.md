# src/ —— 定位器正式源码

> 本文件是**活文档**：分层、依赖方向、每层职责随代码同步更新。

## 一、包结构

包名就叫 src（2026-11-13 架构基线裁定，不设 evident/ 层）。
入口统一为 python -m src。

```
src/
├── __init__.py         LAYERS 常量（11 层）
├── __main__.py         入口分派：run / verify
├── config/   L0   路径、参数、方法注册         零项目内依赖
├── ir/       L1   分词、BM25、RRF              纯函数，零 IO
├── data/     L2   Issue / 快照 / 缓存          只读
├── index/    L3   文件索引、函数索引、多查询
├── world/    L4   源码访问、账本、轨迹
├── selection/ L5  窗口、读序、候选构造         **核心创新**
├── evidence/ L6   证据状态、关联、动作
├── reasoning/ L7  模型调用、提示、规划、判断
├── pipeline/ L8   臂、单轮、多轮、定位入口
├── evaluation/ L9  Gold、指标、统计            **唯一读 gold**
└── cli/      L10  批量运行、三级验证           **唯一调 evaluation**
```

## 二、依赖方向（严格单向）

```
config -> ir -> data -> index -> world -> selection -> evidence
       -> reasoning -> pipeline -> evaluation -> cli
```

三条不可破的约束：

| # | 约束 | 为什么 |
|---|---|---|
| 1 | config / ir 不 import 任何上层 | 底座必须能被任何层安全引用 |
| 2 | pipeline 不得 import evaluation | 预测与轨迹先定型，评测事后独立进行。若 pipeline 能拿 gold，隔离就靠自觉 |
| 3 | evaluation/gold.py 只被 cli/ 调用 | 由 cli/verify.py 的 V-3 静态 import 图检查强制 |

第 2 条是**构造性**的：Locator.locate(iid) 的签名里没有 gold 参数，
返回时 pred 与 trace 已定型。

## 三、每层职责与禁区

| 层 | 职责 | **不做**什么 |
|---|---|---|
| L0 config | 路径解析、预注册参数、方法注册表 | 不持有运行状态 |
| L1 ir | tokenize / BM25 / RRF | 无 IO、无项目内依赖 |
| L2 data | 读 issue、读快照、缓存与内存闸门 | **零写入**；不读 patch / test_patch |
| L3 index | 产出文件序与函数序 | 不构造候选、不分配预算 |
| L4 world | 源码访问与记账 | 不接收 gold；不判断相关性 |
| L5 selection | 窗口 / 读序 / 检查计划 | 不重算 BM25、不读源码、不调模型 |
| L6 evidence | 证据状态与五动作 | **不让模型给排序** |
| L7 reasoning | 唯一模型出口、两份提示、解析 | 不做排序、不读源码文件 |
| L8 pipeline | 编排 | 不 import evaluation |
| L9 evaluation | 指标与检验 | 不改已保存的在线预测 |
| L10 cli | 批量运行与验证 | 不含算法 |

## 四、核心创新所在

selection/read_order.py 是本项目唯一被验证有强效应的机制：

| 开关 | 取值 |
|---|---|
| 排序 | block（文件块拼接）/ global（窗口内全局 s0_rank） |
| 剔测试 | False / True |

**两个开关必须独立**，因为它们的效应分解随 K 变化：

| K | 剔测试 | 排序 | 合计 |
|---|---:|---:|---:|
| 6 | +7.53pp | **+4.03pp** | +9.68pp |
| 8 | +7.53pp | +4.57pp | +11.29pp |
| 10 | +7.53pp | +4.57pp | +12.63pp |
| 20 | +9.14pp | +6.72pp | +14.25pp |

剔测试的贡献恒定（+28 gold @K<=10），排序的贡献随 K 增长。
生产 read_budget=6 属于 K=6 档——**报告生产效果时不得引用 K=10 的数**。

## 五、两个预算必须分开

| 预算 | 字段 | 含义 |
|---|---|---|
| 读取预算 | settings.read.reads = 6 | 实际送进模型上下文的函数体个数 |
| 输出预算 | settings.output.top_k = 10 | 最终返回的候选个数（评测分母的 K） |

重写前这两个量共用一个 budget 参数，导致「K=6 的生产读数」与
「K=10 的离线召回」被反复混用，出过不止一次口径错误。

## 六、验证（python -m src verify）

| 级 | 内容 | 抓什么 |
|---|---|---|
| V-1 逐位 | file / single / multi 三条序与旧实现逐元素相等 | 算法被改动 |
| V-2 指标 | 四格 x 四 K 与权威基线逐格相等 | 接线错了 |
| V-3 隔离 | 在线层无 import evaluation | gold 泄漏 |

权威基线（runs/009-mechanism-library/20261113T2039-locator-2x2，300 题 / 372 gold）：

| 格 | K=6 | K=8 | K=10 | K=20 |
|---|---:|---:|---:|---:|
| A block 不剔 | 86 | 92 | 97 | 117 |
| B block 剔 | 114 | 120 | 125 | 151 |
| C global 不剔 | 101 | 109 | 114 | 142 |
| D global 剔 | 122 | 134 | 144 | 170 |

## 七、测试边界

tests/ 只覆盖**零数据、零模型、零 IO 的纯函数**：

- test_ir_*.py 与 004/coverage004.py 逐位比对（分词、BM25、RRF）
- test_index.py  is_test_path、多查询切分、rrf_lexi 平局规则
- test_selection.py  排序键与两个开关的正交性
- test_config.py  注册表与路径解析

需要建池或调模型的验证一律走 cli/verify.py（约 25 分钟、峰值约 500MB），
不进 pytest。

## 八、定位效果评价体系（2026-11-14 追加）

评价协议活文档：[docs/design/2026-11-14-定位效果评价体系.md](<docs/design/2026-11-14-定位效果评价体系.md>)。

| 模块 | 口径 | 状态 |
|---|---|---|
| `evaluation/metrics.py` | V-2 回归锚点：五项指标、分母 `gold_total = 372`、m=0 记 0 | **冻结，一字不改** |
| `evaluation/ranking.py` | 新评价协议：主表 7 项（③C 删除 Acc）、Micro 372 / Macro 294 / All-hit 294 / 文件级 300 | 本版新增 |
| `evaluation/report.py` | 追加三口径聚合与阶段报告，原 `aggregate()` 不改 | 追加 |

两套口径存在同名函数（`recall_at_k` 等），**刻意不摊到包顶层**，调用方必须用模块限定名：

```python
from src.evaluation import ranking, metrics
ranking.recall_at_k(pred, targets, k)   # m=0 -> None（不可评价样本）
metrics.recall_at_k(pred, targets, k)   # m=0 -> 0.0（V-2 锚点）
```

冻结的 K 集合 `KS = (1,3,5,6,8,10,20)`，历史的 `HISTORICAL_KS = (6,8,10,20)` 必须是其子集。

**第一版只交付评价代码与纯函数单测，不产生新的性能结论**；真实数值待真实模型端到端时一次产出。
