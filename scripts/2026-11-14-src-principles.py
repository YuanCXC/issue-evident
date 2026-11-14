# -*- coding: utf-8 -*-
"""src/ 逐阶段设计原理数据。由 2026-11-14 只读核对与既有实验读数产生。
每条 = (阶段, 一句话原理, 为什么这样设计, 不这样做会怎样, 实测证据 / 数字, 来源层)
"""

PRINCIPLES = [
    dict(
        id="S1", title="S1 问题理解 · 为什么只让 issue 进模型",
        claim="输入里只要有一个答案字段，后面所有「提升」都无法归因。",
        why=["task.jsonl 里同时含 patch / test_patch / FAIL_TO_PASS，那是修复后的答案。",
             "定位任务的定义是「给问题描述 + 修复前源码」，读答案等于把 gold 漏进在线流程。",
             "所以 data/issues.py 的 _ALLOWED_FIELDS 写死三个键，其余键即使存在也不进任何对象。"],
        cost="一旦读入答案，V-3 隔离检查失去意义，端到端指标全部作废。",
        evidence="data/ 全程只读；evaluation/gold.py 是唯一读答案的层，由 V-3 ast 静态检查强制。",
        layer="L2 data / L9 evaluation"),

    dict(
        id="S2", title="S2 检索 · 为什么用 RRF 而不是加权求和",
        claim="四路的分数尺度不同，加权会把某路的量纲差异当成信号。",
        why=["R1 内容 BM25、R2 路径 BM25×3、R3 符号命中计数、R4 PRF 二次打分，数值范围互不可比。",
             "RRF 只取名次 1/(60+rank)，不取分数，四路天然可加。",
             "查全率靠四路互补：issue 点名文件走路径路，提到函数名走符号路，用词不一致走 PRF 路。"],
        cost="实测 2x / 3x 加权都更差（§4.25）；rrf_k 取 10/20/100 也都不优于 60。",
        evidence="四路 = content / path×3 / symbol / PRF；rrf_k=60；PRF 取 R1 前 5 文件的 idf 高词扩展 10 个。",
        layer="L1 ir / L3 index"),

    dict(
        id="S2b", title="S2 函数序 · 为什么函数名要重复 2 次、排序键要三级",
        claim="排序必须逐位可复现，否则历史读数无法比对。",
        why=["函数语料 = tokenize(qname)×2 + 函数体词元：名字里的关键词比正文里偶然出现一次更该被重视。",
             "只用 -score 排序时，同分函数的相对次序取决于 dict 迭代序，同一输入两次运行产生不同序。",
             "故排序键固定为 (-score, path, qname)，三级兜底全部必须。"],
        cost="改排序键会同时改动 W2 窗口与 global 读序，两个效应混在一起，消融无法归因。",
        evidence="qname_repeat=2；W2 定义绑定在函数序上：改函数排序 → 窗口与读序同时变。",
        layer="L3 index"),

    dict(
        id="S2.5a", title="S2.5 窗口 · 为什么默认 W2 而不是覆盖更高的 W1",
        claim="更高的文件覆盖不等于更好的定位，必须用配对检验判稳定优势。",
        why=["W1 = 文件层四路 RRF 前 15，覆盖 241/300；W2 = 函数序首现 15 文件，覆盖 221/300。",
             "W1 覆盖更高，但 P2(W1) vs P1(W2)：K=10 为 40.59% vs 38.71%，差 +1.88pp。",
             "配对 McNemar p=0.1185（K=6 p=0.0654，K=20 p=0.6636）—— 三个 K 全部不显著。"],
        cost="若因「覆盖更高」就换 W1，等于把噪声当收益。故 W1 保留为可切换方法但不作默认。",
        evidence="预注册裁定：相同实际预算下不能稳定优于 P1，就直接采用 P1。W2 窗口内 gold 276/372 = 74.19%。",
        layer="L5 selection"),

    dict(
        id="S2.5b", title="S2.5 ★ 核心创新 · 为什么文件边界不能当读名额边界",
        claim="分层定位把「先选文件，再在文件内分配读名额」当成理所当然，于是文件边界同时是名额边界。",
        why=["块序下：一个文件的全部函数读完才换下一个。若这个文件函数多，全部读名额被它吃掉。",
             "更糟的是窗口里 49.0% 的候选是测试函数，而真实需改函数落在测试文件的数量为 0/372。",
             "本项目把两件事拆开：window.py 决定「哪些文件有资格」，read_order.py 决定「窗口内谁先读」。",
             "global 序按 (s0_rank, path, qname) 全局排序，一个文件里排第 500 的函数不会挡住另一个文件里排第 3 的。"],
        cost="这不是模型选错了，是名额被构造性地浪费 —— 读集合变大只是给选择器更多原料，输出序列可以一个字不变。",
        evidence="267 题实测：62.5% 的题前 20 次检查全落在 1 个文件；前 10 检查覆盖文件数 1.18 → 5.68；测试实体占名额 42.6%（2275/5340）；首个窗口文件是测试文件的题 121/300 = 40.3%。",
        layer="L5 selection"),

    dict(
        id="S2.5c", title="S2.5 2×2 · 为什么两个开关必须正交",
        claim="两个因素合成一个开关，就无法发现它们的效应随 K 变化。",
        why=["read_order（block|global）与 exclude_tests（False|True）是独立布尔量，构成 A/B/C/D 四格。",
             "剔测试的贡献恒定 +28 gold @K≤10（因为 gold 落测试文件为 0，删掉不损失真目标）。",
             "排序的贡献随 K 增长：K=6 +4.03pp、K=10 +4.57pp、K=20 +6.72pp —— 预算越宽，跨文件交错越有用。"],
        cost="若合并成一个开关，生产 read_budget=6 的效果会被错报成 K=10 的 +4.57pp（真值 +4.03pp）。",
        evidence="交互项 = 0，两条分解链之和精确相等：K=6 +28 然后 +8；K=10 +19 然后 +31。McNemar A vs D：K=6 只A=13 / 只D=54 / n=67，p<0.0001。",
        layer="L5 selection / L8 pipeline"),

    dict(
        id="S3", title="S3 源码表示 · 为什么 full 是唯一默认",
        claim="省 token 不是目标，判断质量不变前提下的省 token 才是。",
        why=["signature 已测为否：可用线索仅 1.2%，模型看不到实现细节就没法判责任。",
             "calls（调用骨架）只在子集上测过函数层恢复率 62/129、省 37.4% 词元，从未端到端验证。",
             "若候选集合与检查顺序完全相同，表示改变不会改变检查前的候选覆盖率 —— 它只影响模型判断质量。"],
        cost="把未经端到端验证的表示设为默认，等于用「更省」掩盖「更不准」。",
        evidence="registry 把 signature / calls 标为 experimental；representation 默认 full（最多 60 行）。",
        layer="L4 world / L0 registry"),

    dict(
        id="S4a", title="S4 规划 · 为什么 anchor 必须逐字校验",
        claim="模型经常臆造 anchor，不校验则「待查集合」整个是假的。",
        why=["plan() 让模型从 issue 拆 2–5 条约束，每条给出 anchors（代码标识符）。",
             "anchor 用来把约束关联到候选函数，决定「哪些函数可能满足这条约束」。",
             "三道校验：JSON 可解析 / constraints 非空且每条有 cid+≥1 anchor / anchor 真的在 issue 原文出现过。"],
        cost="臆造 anchor 会关联到不存在的符号，后续五动作的扩张、暂停、恢复全部建立在假集合上。",
        evidence="parse_constraints 拒因分类记录：unknown_cid / no_anchor / anchor_not_verbatim / bad_shape；解析不出约束则显式退回 BM25 序并记 plan_ok=False。",
        layer="L7 reasoning"),

    dict(
        id="S4b", title="S4 证据闸门 · 为什么 evidence 必须逐字出现在函数体",
        claim="让模型给排序，机制就退化成一次重排；给可核验的证据，才能把「判断」变成可审计的事实。",
        why=["judge() 只负责解析 (函数, 约束, 判断, 证据) 四元组，不判断证据可信度。",
             "install() 是唯一证据安装入口：evidence 必须逐字出现在 body_raw 里（大小写敏感），不过闸当场撤销记 retracted。",
             "certify() 二次确认；被撤销/降级的判断不进 support/counter 计数。"],
        cost="解析失败是工具问题，闸门不过关是模型问题 —— 混在一起会把工具失败伪装成模型行为，曾错过三次。",
        evidence="judge_ok 只认「能映射到真实 (path,qname) 的判断」；map 全失败时判 False，该题标无效、不进分母。",
        layer="L6 evidence / L7 reasoning"),

    dict(
        id="S4c", title="S4 动作 · 为什么 value() 与 rank_key() 必须是两个分",
        claim="探索要看「还有多少没查清」，利用要看「已有多少证据」，合并会让已查清的函数被反复读。",
        why=["value()（探索）= w_support·support + w_unres·strong + w_s0·s0norm + w_counter·counter，用于选下一个读谁。",
             "rank_key()（利用）= (-support, +counter, -unresolved_linked, +s0_rank, +path, +qname)，用于最终输出哪些。",
             "五动作 expand→continue→switch→pause 里，continue/switch/expand 的 argmax 都必须用 -s0_rank 兜平局。"],
        cost="平局不兜底会让同分候选次序取决于 dict 迭代序，同一输入两次运行读出不同函数，历史读数无法复现。",
        evidence="VALUE_EPS=1e-9；link_mode=name_only（三路全开会让待查集合膨胀到覆盖几乎全部候选）；max_steps=200。",
        layer="L6 evidence"),

    dict(
        id="S5", title="S5 排序 · 为什么不让模型给最终名次",
        claim="排序交给模型，证据状态就降级成一次重排，前面所有可审计性都白做。",
        why=["rank_key 是预注册的程序化排序键，全部由可核验的证据计数与确定性兜底组成。",
             "s0_rank / path / qname 三级兜底保证逐位可复现。",
             "model_pick（B1 形态）在子集上 55/129 = 42.6% vs 零调用 25/129 = 19.4%，+23.2pp，但从未进端到端。"],
        cost="把未端到端验证的方法设默认，违反「已验证方法优先」的架构裁定。",
        evidence="ranking 默认 evidence_state；bm25 / model_pick 均标 experimental。",
        layer="L6 evidence / L8 pipeline"),

    dict(
        id="BUDGET", title="两个预算 · 为什么 reads 与 top_k 绝不能合并",
        claim="实际读进上下文的函数数，与最终返回的候选数，是两个不同的量。",
        why=["read.reads=6 约束 check_plan（真正读进模型上下文的函数体）。",
             "output.top_k=10 是最终返回候选数，也是评测分母上的 K。",
             "只读取 6 个函数、最终输出 10 个候选时，依然可以计算 Recall@10 —— 因为 candidates() = ordered + pool_floor，最终输出未必是已读集合的子集。"],
        cost="重写前两者共用一个 budget 参数，导致「K=6 的生产读数」与「K=10 的离线召回」被反复混用，出过不止一次口径错误。",
        evidence="多轮流程用 rounds×per_round=16，不受 read.reads=6 约束；2×2 基线在 K=6/8/10/20 分别报数，K=6 才是生产档。",
        layer="L0 config / L8 pipeline / L9 evaluation"),

    dict(
        id="ISO", title="隔离 · 为什么 evaluation 要放在 src 内却只许 cli 调用",
        claim="评价口径是方法的一部分，但 gold 绝不能进在线流程。",
        why=["放 src 外会导致「哪份代码算官方口径」长期不清；放进来但隔离调用路径，同时满足两件事。",
             "构造性隔离：Locator.locate(iid) 签名里没有 gold 参数，pred 与 trace 在返回时已定型。",
             "时序性隔离：评测在落盘之后独立进行，结果不能修改已保存的在线预测。"],
        cost="若 pipeline 能拿到 gold，隔离就只靠自觉；V-3 静态检查会立刻报违规。",
        evidence="V-3 检查在线 8 层（pipeline/selection/evidence/reasoning/index/world/ir/data）无 import evaluation，PASS。",
        layer="L8 pipeline / L9 evaluation / L10 cli"),
];

