# 完整公开基准

`lite-skeleton.json`在当前Lite参数上启用一次需求保持的骨架联合选择，其余模型与资源上限沿用原设置。`--set skeleton_selection=true/false`用于内部机制对照；同配置还可使用既有`requirement_mode`与`gap_mode`开关检验交互增量。原`lite.json`保持基线身份。功能测试与预检不构成质量提升，详见[融合设计](../../docs/骨架联合选择与需求保持融合-2026.10.26.md)。

本目录运行当前定位器，不重写另一套算法。`lite.json` 对应官方 SWE-bench Lite 300 条，`verified.json` 对应官方 Verified 500 条；配置与入口相邻。模型使用根目录现有 `.env`，不在实验配置中指定或更换。

```powershell
python -B exp/benchmark/run.py --config exp/benchmark/lite.json --preflight
python -B exp/benchmark/run.py --config exp/benchmark/verified.json --preflight
python -B exp/benchmark/run.py --config exp/benchmark/lite.json
```

预检只核对实例、仓库、提交、Issue 摘要、已有需求和修复前快照，不调用模型，也不读取 patch。名单由 [构建脚本](../../scripts/benchmarks.py) 生成，构建来源见[公开基准准备](../../docs/公开基准准备-2026.10.5.md)。预检中的输入问题不剔除任务；真实运行仍尝试完整名单并单列运行失败。

`run.py` 复用 `exp/common/runner.py` 的定位、离线 Gold 和逐任务保存。在线对象始终只含白名单输入，patch 只在定位结束后构建 Gold。每次新建独立输出目录，保存源码版本、模型身份、数据版本、完整实例清单和分片身份。

可以按实例 ID 排序后确定性分片。编号从零开始，三个分片分别运行：

```powershell
python -B exp/benchmark/run.py --config exp/benchmark/lite.json --shard-count 3 --shard-index 0
python -B exp/benchmark/run.py --config exp/benchmark/lite.json --shard-count 3 --shard-index 1
python -B exp/benchmark/run.py --config exp/benchmark/lite.json --shard-count 3 --shard-index 2
```

将三个实际产物目录传给汇总入口：

```powershell
python -B exp/benchmark/report.py --cohort data/处理数据/公开基准/swebenchlitevalidated.json --run <分片0产物目录> --run <分片1产物目录> --run <分片2产物目录> --output exp/results/benchmark/lite-report
```

`report.py` 拒绝缺片、重复片、遗漏或重复任务、混合源码或模型、变化的数据输入及缺少完整排名的产物。汇总使用完成任务分母，完成但空预测计零，客观 N/A 粒度排除，运行失败和 Gold 异常单列；不会把少于 300／500 条的运行当作完整基准。

`--reevaluate` 复用现行离线 Gold 构造器重评，原预测、模型用量和定位源码身份保持原样；重评源码身份另存为 offline_reevaluations。diff 头部行号与修复前源码不一致时，只接受完整旧侧文本的唯一精确匹配，并按每个 hunk 的实际偏移映射修改块及插入锚点。无匹配或多处匹配仍报 Gold 异常，不模糊猜测位置。零旧侧行的插入锚点位于头部旧行号之后。

指标版本为 `localization-ranking-v3`。原 Top-5 文件、Top-10 混合实体及其函数投影的指标继续保留原字段与含义。新增 `native_*` 使用完整的已检查有效位置排名；完整函数排名从全部实体预测投影，保留错误函数，不使用 Gold 过滤。`native_file_mrr/map`、`native_function_mrr/map` 不截断，NDCG、Recall、Precision 等仍在字段中标明 K。

完整排名的范围是当前搜索实际检查且符合输出准入条件的位置，不代表全仓库所有实体。短列表是对应完整列表的前缀；类别较多时，原混合 Entity Top-10 与原生 Function Top-10 是两个不同评价范围。旧产物没有完整列表，原生指标记为不可计算，不能补造预测或将原截断指标改名。

公开阈值按[最高值表](../../docs/公开排名指标最高值与优化目标-2026.10.5.md)使用“最高值减绝对 0.10”。Lite 300 只对齐 File MRR/MAP 与 Function MAP，Verified 500 对齐 Function MRR 和 File MAP。报告不会因部分指标达标宣布整个目标完成。

`--author-labels data/处理数据/公开基准/locagentlite` 可在完整 Lite 300 预测上补算 LocAgent 274 条的作者范围指标，无需额外模型调用。该目录由 [locationlabels.py](../../scripts/locationlabels.py) 重建。报告检查父名单摘要、274 个身份、26 个排除实例及独立标签；不在在线阶段加载标签。

作者 Function 包括类，并将构造方法归并到类，因此从完整 ENTITY 预测投影 path:symbol，归并去重后再截断；错误实体仍保留。作者 Recall／NDCG／Precision 单列为 author_*，不与纯 callable 的 native_function_* 混用，也不套用作者非标准 MAP 口径。本项目按完成分母评价，失败单列，与作者失败计零的聚合差异需随结果记录。完整 300 条和开发子集不能冒充作者范围。
