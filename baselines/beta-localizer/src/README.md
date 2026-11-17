# src 源码架构设计

2026-10-26新增`inspection/skeleton.py`，复用现有模型API，一次联合骨架选择为原需求分配深读机会；`ContextReader`统一计量骨架暴露，`SearchUnit`保留选中队列，`SearchEngine`衔接实际读取与原S4。模型选择不直接生成Evidence或定位分数。两版六题四臂开发消融已完成，修订版函数收益未重现，默认关闭；详见[设计与验证](../docs/骨架联合选择与需求保持融合-2026.10.26.md)及[真实实验记录](../exp/research/skeleton-integration-20261026/results.md)。

2026-10-13：`Localizer._create_engine` 提供引擎组装边界，默认仍返回原 `SearchEngine`；隔离研究可继承该入口复用相同需求适配、快照、模型、用量及失败保存，不在正式模块导入实验或Gold。第50轮文件作用域获取仅在exp子类中启用，默认策略不变。

2026-10-11 工程效率对照增加 `score_cache_mode=shared／isolated`，默认 shared；isolated 为每个任务保留独立、同容量的评分缓存，评分键、输入、公式和输出准入保持原样。用量新增逐请求耗时及可嵌套阶段计时，源码检索、评分、读码、解析和索引均显式计量。实验的主次输出协议与效率汇总在 exp 管理，不由在线模块读取 Gold 或费用配置。

修订：v1.31 撤回无定位净收益的结构分支（2026-10-07）。默认保留单路径、实体实现检索、需求条件重排、统一模型API及终端实体语义选择。第十六至二十轮、第二十二至二十六轮、第二十八及二十九轮无稳定整体收益的实现已撤回。第二十一轮前瞻及第二十七轮事实能力保留。二十九轮三组各24条完成，非支配分支主召回未超过同能力单路径或广度对照，代码由历史8502b43保管；第四项尚未成立，默认不变。

当前公开入口为 Localizer(repository, options).localize(task)，返回 File/Entity/Span、需求状态、停止原因、用量和 trace 引用。初始不创建 Branch。scorer_mode=discriminative通过env的RERANK_MODEL调用统一API。control_mode支持默认single_path与实验frontier_single／lookahead。feedback_mode可选off、selective、always，默认off，后两者末尾至多一次实体语义选择；实际传输重试另计，不更换env模型。

2026-10-26输出预算修订：`RuntimeOptions.max_output_tokens`统一传入骨架选择与终端语义选择，实际值写入运行清单和请求事件。它限制生成输出，与`max_inspected_tokens`的唯一源码读取预算独立；DeepSeek中包含思考和正文，不要求生成满额。正式默认仍为既有GLM的8192；本次隔离DeepSeek研究入口按官方默认使用131072，原方法与融合方案一致、思考low、并发1，且可显式指定。详见[输出预算与输入审计](../exp/research/skeleton_replacement_20261026/README.md)。

当前不支持 feedback_context 参数，终端继续展示已读前缀；片段表示试验只能在历史 f57e3bb 中复现。没有在现行源码留下未采用的片段重排接口。

当前不支持 feedback_scope，分层判定及配置仅在历史 7b5e110 中复现。原始结果、局部源码审计、失败及调用量完整保留，不把新增语义能力或局部小幅改善当作 C3 控制收益。

第二十四轮渐进检查没有超过原强版本，已撤回 inspection_mode、补读及预览升级接口、窗口拒收状态和失效测试。历史实现 394f22f 保管完整流程，现行仍按原源码访问契约检查候选，不将该负结果计作第四项贡献。

## 1. 源码与实验的边界

src 提供可复用的定位能力：加载需求、获取仓库信息、评分、检查、推进搜索和生成位置结果。

实验参数、配置文件读取、数据集切分、运行批次、baseline、训练、Gold 与评价由 exp 管理。JSON 放在对应实验目录，与入口相邻。src 接收 RuntimeOptions 和已经组装的组件，不查找实验配置文件，也不 import exp。

源码采用平铺结构：入口模块和公共模块直接放在 src，六个职责目录分别作为包。公开入口为 localizer.py 中的 Localizer.localize(task)，调用方使用 from localizer import Localizer。下文模块相对路径均以 src 为根。

2026-10-11：`Localizer._review(engine, state)` 明确搜索完成后的终端边界，默认仍执行原 `engine.review`。研究入口可继承该边界，对同一次搜索状态进行终端消融；在线模块不导入实验或 Gold。缓存的只读值可通过 `MemoryCache.fork()` 共享，分叉的容量和访问顺序独立；终端对照分别使用独立账本、模型缓存与已耗时间基准。

## 2. 当前目录

```text
src/
├── README.md
├── localizer.py            # 准备输入，调用引擎，组织最终结果
├── contracts.py            # 不可变输入、位置、证据与操作契约
├── options.py              # 运行参数类型与合法性检查
├── requirements.py         # 已有需求加载、适配；可注入缺失时的生成接口
├── result.py               # 位置合并、三级排名组织与输出
│
├── repository/
│   ├── runtime.py          # 只读连接、快照绑定、源码读取与坐标校验
│   ├── index.py            # 快照内的路径、符号、全文索引查询
│   ├── facts.py            # 短程序事实匹配及真实实体／区间入口
│   ├── syntax.py           # 实体、语句块及程序事实解析
│   └── relations.py        # 定义、引用、调用、导入等关系查询
│
├── retrieval/
│   ├── cues.py             # 从需求及已发现代码提取线索
│   ├── base.py             # Operator 接口与执行上下文
│   ├── bootstrap.py        # FTS、PathSearch、SymbolSearch
│   ├── entity.py           # 基于实体实现正文的 BM25 检索
│   ├── facts.py            # 同一事实匹配的实体／区间粒度对照
│   ├── structural.py       # Definition、Reference、Caller 等结构算子
│   ├── artifacts.py        # Test、Doc、Config、Guard 搜索
│   └── executor.py         # 注册、合法性、执行复用与候选来源登记
│
├── ranking/
│   ├── features.py         # 准备评分输入与必要特征
│   ├── scorer.py           # 修复相关性、需求支持度的评分适配
│   └── ranker.py           # 召回融合、软筛选、批量增量评分及排序
│
├── inspection/
│   ├── context.py          # 代码预览、片段选择、读取及引用校验
│   ├── inspector.py        # 从已访问代码构造当前需求的 Evidence
│   ├── spans.py            # 从实际语句块生成、细化 Span
│   ├── skeleton.py         # 跨需求骨架选择与深读目标编号校验
│   └── selector.py         # 对已读实体按需执行语义选择
│
├── search/
│   ├── state.py            # SearchUnit、Branch、SearchState
│   ├── engine.py           # 唯一搜索循环、调度及状态推进
│   ├── strategy.py         # 围绕当前缺口提出有目的的动作
│   └── policy.py           # 动作价值、停止与路径控制
│
└── infra/
    ├── api.py             # env 设置及聊天、embedding、rerank HTTP API
    ├── models.py          # embedding、判别式、生成式模型执行适配
    ├── cache.py           # 通用缓存存储与输入身份计算
    ├── usage.py           # 逐请求、样本、token 与代码访问用量
    └── trace.py           # 统一事件与可恢复轨迹记录
```

各包已有 __init__.py 和中文 README，图中省略重复列示。算子按共性放在文件中，每个算子仍具有独立的 applicable/retrieve 接口与测试。

## 3. 数据与参数的归属

contracts.py 定义 Task、Requirement、SearchCue、Candidate、Evidence、LocalizationResult，以及短期操作所需的 SearchAction、ControlDecision、CodeView 等数据契约。SearchUnit、Branch、SearchState 统一定义在 search/state.py。

LocalizationResult 的 files/entities/spans 保留展示限制，rankings 同时保存完整文件、实体及独立函数排名，ranking_scope=inspected 表示已经检查且符合输出准入条件的位置。函数从全部实体按类型投影，避免展示截断中的类挤占函数位置。result.py 只导出已有位置，不新增源码读取或模型请求；没有保存完整排名的历史结果不能推测其原生函数排名。

Requirement 不可变。Candidate 使用快照和真实坐标确定位置身份；各需求的匹配分数、处理状态和解释放在对应 SearchUnit。修复相关性缓存取决于实际评分查询与已读源码：规则参考查询 Issue，API 重排结合当前需求与 Issue 标题。不同需求的条件查询不能共享分数，物理源码视图仍共享。

CodeView 是一次阅读的临时数据，包含路径、真实区间、文本、完整性及读取来源。它用于连接代码读取与评分，不构成新的长期对象体系。完整性区分预览、部分主体和完整实体，避免将截断文本当成全量检查。

options.py 定义模型调用模式、控制模式、目标角色、输出限制、阈值和运行边界等参数类型。文件路径由调用方提供，模型名、API 连接与密钥统一从 env 读取；options.py 不读取 JSON，不包含任务集、模型连接或 Gold 配置。

requirements.py 默认加载当前已有需求，完成字段适配与 ID 检查。未来数据集确实缺需求时，可注入生成器；当前数据无需新增模型请求，也不增加独立 generator 包。

## 4. 各层职责

| 模块 | 负责 | 交给其他模块 |
|---|---|---|
| repository | 位置存在性、源码、索引、解析事实及关系 | 需求相关性和搜索决策 |
| retrieval | 线索、合法检索动作、检索复用及候选来源 | 深读选择和修复相关排序 |
| ranking | repair_score、requirement_support、融合与候选排序 | 哪个搜索动作值得执行、何时停止 |
| inspection | 真实代码视图、Evidence、Span 和引用校验 | 实验 Gold 与路径控制 |
| search | 当前缺口、动作优先级、反馈路由、调度和控制 | SQL、模型传输及评价标签 |
| infra | 模型执行、通用缓存、用量和 trace | Requirement Type 路由、业务提示词及候选准入 |
| result.py | 合并坐标、保留归属、组织三级结果 | 启动新检索、源码读取或生成式判断 |
| localizer.py | 在线流程的初始化与收尾 | 每轮搜索和状态变更 |

### 4.1 repository

所有 SQL 留在 repository，Runtime 统一提供快照范围内的查询与读取能力。index.py 的 Top-K 选择必须已经限制到当前 repo/base_commit 的文件版本集合。

syntax.py 负责与需求无关的源码结构事实；relations.py 负责关系解析与查询，记录解析方法和可靠性。inspection 将这些事实关联到当前需求，不再维护第二套 AST 或调用图。

本层可以使用 infra/cache.py 的通用存储。它不执行模型评分，不读取搜索状态；不构建全仓库调用图作为每题默认步骤。

### 4.2 retrieval

base.py 定义 RetrievalOperator 和显式执行上下文。bootstrap.py、structural.py、artifacts.py 实现不同原语，executor.py 管理注册、适用性检查与执行。

结构算子引用已存在的 Candidate；Caller/Callee 检查 callable 能力。相同快照、算子和完整参数的物理结果可以复用，但每次逻辑调用分别登记需求与来源，不能复制上一条需求的相关判断。

当前保留精确、文本和结构通道。向量通道有开发集收益后再增加对应实现，无需预建未使用的模块。

### 4.3 ranking

features.py 从 Task、Requirement、CodeView、程序事实和来源构造评分输入，不自行读取源码。

评分输入先按版本和真实行号合并已访问片段，重叠预览不重复进入模型输入；保留实际区间，不补全未读代码。相同源码内容及区间复用评分缓存，源码新增或变化则重新评分。

scorer.py 提供 Issue 级修复相关性和需求支持度适配。初期修复 scorer 使用 Issue 级 Gold 训练；需求支持度采用规则或经验证的判别式模型。Issue Gold 不被直接复制为所有 Requirement 的标签。

当前规则参照采用连续评分，保留高匹配候选之间的差异；模型版本由 RuleScorer 声明并用于评分缓存和 manifest，开发对照记录见 [优化记录](../docs/优化记录-2026.10.4.md)。

ranker.py 合并通道排名、过滤重复位置、组织批量评分、缓存稳定分数并形成当前需求队列。低分只影响优先级；明确坐标错误由 repository/retrieval 处理。

动作扩展价值统一在 search/policy.py 计算。ranking 不依赖某个控制器，也不因为动作可执行而给位置提高修复分数。

### 4.4 inspection

context.py 同时提供排序预览和后续必要阅读。Engine 先取得 CodeView 再传给 Ranker，排序器不会隐藏额外读码。预览、事实检查和反馈使用同一源码缓存，代码暴露量持续记录。

inspector.py 使用已访问区间与程序事实构造 Evidence；spans.py 依据真实语句块产生局部 Candidate。Inspector 不默认调用 LLM，也不调用 Ranker；产生的位置和事实由 Engine 交给排序组件处理。

基础坐标检查属于 Runtime，反馈源码引用校验属于 context.py。这里没有前置 Grounding 阶段。

### 4.5 search

engine.py 保存唯一搜索循环。它创建 SearchUnit，执行调度、检索、评分、检查及状态更新，并登记成本。调度起步使用 next_target 函数；后续确实复杂时才拆独立模块。

strategy.py 读取现有线索、候选和事实，提出带 source、purpose、参数及执行条件的动作。不执行检索、不调用模型，不根据 Requirement Type 硬路由。

policy.py 对当前提案计算动作价值，选择 CONTINUE、SWITCH 或 STOP。停止集中在这里，终端 LLM 门控由 Engine.review 处理；没有每轮 Planner／Judge。

inspection/selector.py 只对已经读过的真实实体执行语义选择，负责提示词和整数候选编号校验，不依赖可变 SearchState。Engine 决定是否调用并保留独立 semantic_priorities；模型不生成查询、路径、补丁或新的源码事实。

初始branches为空，当前不执行FORK／BACKTRACK。frontier_single与lookahead共用合法已读入口，后者允许下一实现提前重排。预览与深读共用预算，返回方向不强制准入。第二十九轮实际分支试验已撤回，相关模式和邻域接口不再保留；未采用流程由Git和完整实验产物保管。

### 4.6 infra

api.py 统一读取 env，按 llm、embedding、rerank 分别组装独立提供商的 ApiEndpoint，并执行对应 HTTP 请求。每个角色分别管理地址、凭据、模型、接口路径、超时和重试；仅在调用时要求该角色的连接配置完整。所有模型使用 API，不建立模型 JSON 配置或加载本地权重。models.py 统一管理缓存、生成权限和逐请求用量，不了解需求类型或搜索策略；业务输入和提示词由 ranking、feedback 或需求生成器准备。所有真实请求经过 usage 记录，包括重试和嵌套调用。

cache.py 提供存储与摘要能力。缓存输入身份由各业务模块构造：仓库事实包含快照/内容版本；查询包含完整参数；评分包含模型、文本及证据版本；反馈包含问题、材料和提示词版本。

usage.py 分别记录推理类型、请求、样本、生成份数、token、缓存命中和代码访问。trace.py 记录需求、候选与控制事件；基础设施不会据事件内容作搜索决定。

## 5. 依赖方向

```text
contracts / options / infra
        ↑
repository
        ↑
retrieval / inspection

contracts / infra
        ↑
ranking

retrieval + inspection + ranking
        ↑
search
        ↑
localizer

contracts + 已排序结果
        ↑
result
        ↑
localizer

src 公开接口
        ↑
exp
```

箭头指向使用下层能力的模块。具体约定：

- repository 不依赖 retrieval、ranking 或 search。
- retrieval 不依赖 inspection、ranking 或 search。
- ranking 接收 CodeView 与事实，不导入 search/state.py，也不自行读源码。
- inspection 不依赖 ranking 或 search；候选排序和状态更新由 Engine 完成。
- strategy、policy 读取状态并返回提案/决策，Engine 统一推进状态。
- result.py 接收扁平候选、需求归属和运行摘要，不导入可变 SearchState。
- src 不 import exp，也不读取训练标签、实验清单或实验 JSON。

## 6. 调用链与接口

```text
exp：读取配置，组装 Runtime、模型、Ranker、反馈与记录器
    ↓
Localizer.localize(Task)
    ↓
RequirementProvider.resolve(Task)
    ↓
SearchEngine.run(Task, Requirements, Runtime)
    ├── 创建 SearchUnits / 提取 cues
    ├── next_target / Strategy / Policy
    ├── Executor → Runtime → Candidates
    ├── ContextReader → CodeViews → Ranker
    ├── Inspector → Evidence / Span / 新线索
    └── 保存各需求的候选决策记忆
    ↓
Localizer：记录反馈前结果 → Engine.review → 按需语义选择
    ↓
ResultBuilder.build(已排序候选、归属、状态、用量)
    ↓
LocalizationResult
```

终端语义选择复用已经检查的实体代码，不增加唯一源码检查量。任务时间已耗尽时跳过；调用失败或编号校验失败时保留原结果并记录错误。生成请求及 token 纳入统一用量账本。result.py 只组织已有位置、原分数与独立选择次序，不检索、读码或调用模型。

```text
Localizer.localize(task) → LocalizationResult
RequirementProvider.resolve(task) → Requirements
RepositoryRuntime.bind(repo, base_commit) → SnapshotRuntime
RetrievalExecutor.execute(actions, context) → Candidates
ContextReader.preview/read(candidates, context) → CodeViews
CandidateRanker.rank(task, requirement_context, candidates, views, facts) → ranked candidates
Inspector.inspect(candidate, views, requirement) → Evidence / derived cues
SpanExtractor.extract(candidate, views, facts) → Span Candidates
SearchStrategy.propose_actions(state, unit, branch=None) → SearchActions
SearchPolicy.decide(state, unit, actions, branch=None) → ControlDecision / feedback request
SemanticSelector.select(task, requirements, candidates, views, limit, round, frontier=None) → priorities
SearchEngine.next_target(state) → unit / branch
ResultBuilder.build(candidates, provenance, statuses, usage) → LocalizationResult
```

接口中的临时参数容器在实现时统一，不为每个步骤增加持久化对象。

## 7. 实验配置所在位置

```text
exp/
├── common/
│   ├── config.py               # JSON 读取与参数校验
│   ├── components.py           # Runtime、模型及定位组件组装
│   └── manifest.py             # 参数、模型服务摘要和输入版本
├── main/
│   ├── run.py
│   ├── default.json
│   └── optimized.json
├── optimization/
│   ├── run.py
│   ├── analysis.py
│   ├── coverage.py
│   ├── feedback.py
│   └── *.json                   # 固定开发样本和机制对照配置
├── benchmark/
│   ├── run.py
│   ├── report.py
│   ├── lite.json
│   └── verified.json
├── evaluation/
│   ├── gold.py
│   ├── metrics.py
│   └── replay.py
├── baseline/                    # 按方法分别保存复现实现和配置
└── tests/
```

优化配置引用对应实验配置，最终参数完整写入manifest。在线模块不依赖配置位置；Gold和指标只由离线评价处理。模型训练与FORK／BACKTRACK尚未在现行流程启用，不建立占位目录；撤回试验的实现和专用配置由Git历史保管。

## 8. 实现顺序

先完成 contracts、options、requirements 与最小 Runtime，再建立算子、代码视图、规则排序及可运行的 Engine/result。随后训练 scorer、完善源码表示及停止条件，最后接入按需反馈和经验证有收益的控制能力。

pyproject.toml 分别登记五个顶层模块和六个职责包。运行入口通过安装或统一启动设置提供 src 模块搜索路径；项目内部使用 from contracts import Task、from repository.runtime import RepositoryRuntime 等绝对导入。各职责包的 __init__.py 随实现建立，src 本身作为源码根目录。

各职责包已同步 README。自动验收位于 exp/tests，覆盖真实坐标、快照隔离、需求归属、缓存、三级输出、模型失败、资源限制和离线 Gold。运行入口和配置见 [实验说明](../exp/README.md)；当前交付范围见 [验收记录](../docs/首个可运行版本-2026.10.4.md)。
# 第二十八轮研究入口

第二十八轮完整95条对照中，证据覆盖推进减少重复检查但主召回退化，control_mode=coverage及专用配置／测试已移除，恢复第二十七轮事实能力。历史实现保存在5f0a4b5，完整来源审计与结果保留，详情见[证据覆盖与检查推进试验](../docs/证据覆盖与检查推进试验-2026.10.7.md)。
