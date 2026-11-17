# 位置排序

2026-10-11 工程对照提供 `score_cache_mode=shared／isolated`。shared 沿用原共享缓存；isolated 在每个 CandidateRanker 中保留独立、同容量的 repair/support 缓存，避免源码和索引写入驱逐评分。两模式使用相同需求条件、源码视图身份、模型与公式；新增代码仍重评，不共享不同需求的分数。额外缓存容量属于需记录的本地资源取舍，默认仍为 shared；源码／模型缓存仍按原方式管理。

features.py 只组装调用方提供的 CodeView 和元数据。scorer.py 的 RuleScorer 是零生成调用参考分数，尚未校准为修复概率；DiscriminativeScorer 通过统一 ModelAPI 请求 env 中 RERANK_BASE_URL、RERANK_API_KEY、RERANK_MODEL 对应的独立服务进行批量重排，所有实际请求经过 ModelRunner，不加载本地权重。重排服务不继承 LLM 或 embedding 的连接配置。

当前规则模型标识为 rule-continuous-v2。词面覆盖和名称匹配计算连续原始分，再以 raw/(1+raw) 映射到 [0,1)，避免多个候选被截断成相同满分。模型标识参与缓存身份，并由入口和 manifest 直接读取；该分数仍是未经训练校准的参考值。

features.py 按真实行号合并同一路径、同一快照和文件版本的已访问片段，重复源码只进入评分一次。缓存身份取决于实际代码区间与内容，不受预览/检查拆分和顺序影响；新增源码仍触发重新评分。非连续区间分别保留 view_ranges，不补全未读内容；冲突或跨版本视图明确失败。纯视图合并使用容量受限的缓存，不保存需求相关判断。

判别式重排使用 Issue 标题加当前需求／原文引文作为条件查询，让已有中文需求也进入模型语义判断；候选文档仍仅含已读代码及位置，完整 Issue 保留在任务与后续语义选择中。规则参考模式沿用完整 Issue。无额外需求生成、翻译或新模型。

ranker.py 按实际查询、代码和版本缓存 repair_score，再单独缓存 requirement_support；判别式分数不能只按 Issue 在不同需求之间复用。Issue Gold 不被复制为每条需求的训练标签。相同坐标重复命中只保留最佳来源排名，不因重复次数加分。

本层不读取源码，不依赖 SearchState，不判断停止或选择动作。训练权重与开发集校准属于后续实验阶段。
