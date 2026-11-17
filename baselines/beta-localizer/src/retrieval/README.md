# 候选获取

cues.py 从已有需求、引文及必要的 Issue 上下文提取路径、完整符号、标识符、异常和文本线索，不调用生成模型。线索保留出处，不保证存在。

bootstrap.py 提供 FTS、PathSearch、SymbolSearch。structural.py 提供 Definition、Reference、Caller、Callee、Import、Inheritance、Containment 和 Sibling；Caller/Callee 只接受 callable 候选。artifacts.py 提供 TestSearch、DocSearch、ConfigSearch 和 GuardSearch。

Definition 和 Callee 使用 Repository 的作用域／导入／继承解析，未知绑定不产生全仓库同名边；名称召回仍由 SymbolSearch 完成。解析命中只提供实际实现候选，后续必须按原流程读码、重排及判断修复相关性，不将静态边直接视为相关证据。

entity.py 提供 EntitySearch，使用完整需求文本检索函数实现，补充只按文件正文或符号名获取候选的流程。它只允许无源候选的引导查询，返回真实索引坐标；共享查询缓存仍重新登记当前需求的归属。

executor.py 在统一接口上校验合法性，缓存中立坐标，并为每条需求重新构造 Candidate 和 Provenance。低相关候选的优先级由 ranking 调整，不在这里用相关性阈值硬删除。

facts.py提供研究算子FactEntitySearch／FactSpanSearch；两者共享查询预处理、事实匹配和每需求深度，只改变返回粒度。SPAN只有真实事实坐标与所有者符号，不冒充callable；必须按原流程读取、派生实体与重排。两个算子均无源查询，物理命中缓存继续重建需求身份。当前默认不提出事实动作，真实收益待验证。

第二十九轮NeighborhoodSearch及专用局部邻域接口已撤回：三组各24条完整结果没有证明分支的主要定位净收益。既有Callee／Sibling／Containment和事实检索保持，历史8502b43与实验产物保管撤回方法，不继续注册失效算子。
