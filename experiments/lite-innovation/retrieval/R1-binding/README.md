# R1 独立核验：唯一导入绑定

**复建通过，研究假设未通过。** 审查者在新目录校验原始方法及协议，静态重读 263 个同版本归档，逐题预报字节完全一致（SHA-256 见 sealed.sha256），再调用封存评分脚本得到同一份 R1.score.json。另写 corroborate.py，不调用原预测器或评分器，直接用前端回放的原 045/112 文件与另一份回放标签核对名单、排名、席位、命中和逐对盈亏，全量与分区计数均吻合。这是独立复算，不是独立测试集，也没有重新实现 Python 进口解析器。

|口径|原 112|完整 R1|去 Issue 条件|去唯一|普通词面|同换位数词面|
|---|---:|---:|---:|---:|---:|---:|
|探索 177|160|158|158|158|159|160|
|旧内部复查 86|74|75|74|74|77|76|
|合计 263|234|233|232|232|236|236|

指标是文件 Hit@15。R1 改动 239 题；比原表 4 救 5 伤；比普通词面 0 救 3 伤，同换位数下 1 救 4 伤。逐仓删除后相对直接去 Issue 和去唯一均为 0 到 +1，相对普通词面为 −3 到 −1。any_direct=244、any_rank=250 只是候选池命中的事后上限。未作函数级或终判推断。代码只解析显式模块别名、局部赋值等静态近似；条件重绑定、运行时反射、全部控制流均未覆盖，不是对真实断链的证明。

复算（Python 3.12，在独立副本中）：

    sha256sum -c protocol.sha256
    python -B predict.py A P R/pool.jl D R1.local.jsonl
    sha256sum -c sealed.sha256
    python -B score.py A/gold.jl > checkR1.json
    cmp checkR1.json R1.score.json
    python -B corroborate.py R > check.json
    cmp check.json independent.json

A 为同 Lite 各自预修复归档（按题标识命名的 .tgz）及 cases.jl（iid、commit、rank、extra、snapshot_id）与评分用 gold.jl（iid、gold）；P 是 e136f62d 的 194-s3-behavior-evidence-planning/20261206-bound-verified/packets；R 是前端回放目录；D 是同批静态归档校验表 doc-*.jl（只取 iid、sha256）。预测不按需复算标记过滤，也不读评分文件。输出的本地逐题预测含路径，不要提交。公开目录只含脚本、协议、汇总与散列。
