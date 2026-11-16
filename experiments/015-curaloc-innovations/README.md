# CuraLoc 创新分阶段验证

## 1. 数据与复现

- 冻结使用 012 的 Lite 300 成功结果、同一只读仓库快照和 009 的 BM25 候选缓存。检查从三阶段历史回复重建的排序输入哈希。
- 选取机制只读 Issue、仓库快照和历史模型输出。函数级使用 S1 标签，300 题中 294 题有函数标签，共 372 个真实函数。补丁仅在离线评估中计算源码覆盖。
- 零调用运行不访问模型。真实排序以 014 固定配对样本的前缀为题单，复用相同 Issue、相同排序输入哈希的已确认回复。新排序调用使用硅基流动 `Qwen/Qwen3-8B`，三阶段中仅重跑第三阶段。新工具调用数和嵌入调用数均为 0。
- 每题落盘后释放快照。断点续跑使用同一个 `--run-id` 和相同参数。全部有效行写完后生成 `summary.json`。

## 2. 取证和反馈对照

| 方向 | 实验臂与控制 | 观测量 |
|---|---|---|
| ⑦ 可恢复候选准入 | 排名 4–10 的原文件中未准入的函数。固定补位上限为两块，比较 BM25、已读窗口里的唯一可解析调用、显式关键字与被调函数形参核对。证据补位后沿用同一 BM25 回填顺序。 | 补入真实函数，完整源码可见题数，触发次数 |
| ⑪ 需求覆盖分配 | 从历史检查计划的因果假设和 Issue 标题推导多个词项集合。比较 BM25 补两块、合并需求相关性补两块、优先填补原始已读窗口的覆盖缺口。 | 相同附加块数下的源代码覆盖与 token |
| ⑫ 边际信息收益 | 在相同候选、相同词项权重下，从按 Issue 总相关性排序切换为优先补入原已读源码缺失的词项。每题最多两块。 | 同块数的源码覆盖 |
| ⑯ 问题条件化骨架 | 固定 BM25 补两块后的符号与顺序。保留签名，比较函数体前缀、通用 AST 结构排序、结合 Issue 词项和行为类型的 AST 排序。目标是每个函数 12 行，长签名单独完整保留。 | 旧侧编辑锚点保留率、实际 token、最终排序 |
| ⑰ 渐进源码展开 | 所有候选先保留通用骨架。使用约为完整源码 80% 的估算 token，再按原检查顺序或展开后新增 Issue 词项数恢复完整窗口。 | 锚点保留、实际 token 与排序 |
| ⑱ 同预算证据选择 | 固定第一个源码块和约 80% 的输入预算，比较按原序截取与按单位 token 新增 Issue 词项选完整块。 | 相同预算下可见的真实函数数 |
| ㉑ 需求状态反馈 | 先用和 ⑪ 相同规则选第一块。加入其词项覆盖后重算第二块，固定规则和资源。 | 第二块实际变化题数，覆盖变化 |
| ㉕ 证据充分性停止 | 沿用 ⑫ 的边际收益选择。在新增词项权重低于可匹配权重的 5% 时停止补位，对照固定补一块和固定补两块。 | 丢失的源码覆盖、节省的块数和 token |
| ⑦ ＋ ⑪ | 两块名额中各分配一块给需求覆盖和候选准入，比较静态补位与有源码证据的补位。 | 组合覆盖与成本 |

编辑锚点为参考补丁中删除或替换的旧行，纯新增 hunk 使用邻接旧行。统计限于可与 S1 函数对应且在完整对照的主源码窗口内可见的唯一行。历史因果假设和词项覆盖是需求状态的代理。选择器可以程序化访问源码做词项匹配。`source_coverage` 计入提示的函数身份，骨架是否保留实际编辑内容由锚点单列。

## 3. 冻结产物对照

| 方向 | 实验臂与控制 | 观测量 |
|---|---|---|
| ① 多需求文件定位 | 固定原文件前 8 个，从 BM25 文件候选和原顺位末尾中选余下两席。比较 BM25 顺序、整条 Issue、Markdown 标题与分段查询 RRF。后两臂使用相同的路径及函数名称索引。 | 原始文件窗口真实文件覆盖 |
| ② 文件反馈、⑦ 名称触发准入 | 固定窗口和补位名额。用 S2 的原始理由、假设中唯一匹配的完整路径或限定函数名调序。准入另对照 Issue 中同样的限定名。 | 实际触发题数、文件和候选覆盖变化 |
| ③ 不确定性文件选择 | 用 S1 三视角投票对前 3 个文件的支持度，在分歧最高与最低的题之间转移各两个名额。总文件名额守恒。 | 文件覆盖及名额总数 |
| ⑤ 动态文件窗口 | 每题先留原前 8 个。在同一候选排序下，对照每题补最多两席，与把等量总名额按题级词项新增覆盖重新分配。 | 等总名额的文件覆盖 |
| ⑥ 多需求候选召回 | 原准入函数与缓存交集内固定 20 个名额，比较原全文 BM25、同一名称索引的整条 Issue 及分段 RRF。 | 真实函数入选数和完整入选题数 |
| ⑩ 自适应候选容量 | 固定候选排序，以 Issue 唯一词项数为复杂度代理，在高低组之间转移各四席。总名额与固定 20 的对照相同。 | 候选覆盖及名额总数 |
| ㉖ 修复责任、㉙ 跨粒度排序 | 固定最终候选，比较原顺序、S2 责任角色分、S1 文件优先级分，以及两者联合。 | Func@1 等前位指标、NDCG@10、文件 MRR |
| ㉚ 不确定性校准 | 只评已有输出的函数。按仓库做留一验证，比较只用排序位置与加入文件优先级、S2 分数和检查起点的信息。两个模型使用相同逻辑回归。 | 留出仓库的 Brier 分数、对数损失、分档实际精度 |

## 4. 运行命令

```powershell
python experiments/015-curaloc-innovations/frozen.py --run-id 20261116-frozen-lite300
python experiments/015-curaloc-innovations/budget_calibration.py --run-id 20261116-budget-calibration-lite300
python experiments/015-curaloc-innovations/recover.py --run-id 20261116-reference-feedback-lite300
python -W ignore::SyntaxWarning experiments/015-curaloc-innovations/run.py --run-id 20261116-offline-lite300
python -W ignore::SyntaxWarning experiments/015-curaloc-innovations/run.py --run-id 20261116-offline-paired24 --limit 24
python experiments/015-curaloc-innovations/rank.py --run-id 20261116-live-paired24 --offline 20261116-offline-paired24 --count 24 --arms covered static_skeleton focused_skeleton --preflight
python -W ignore::SyntaxWarning experiments/015-curaloc-innovations/packing.py --run-id 20261116-packing-paired24
python experiments/015-curaloc-innovations/rank.py --run-id 20261116-live-expansion-paired24 --offline 20261116-packing-paired24 --count 24 --arms skeleton plan_expansion --packing-expansion --preflight
```

真实排序命令完成预检后可省去 `--preflight`。确认同一端点的前序批次已结束才启动。
