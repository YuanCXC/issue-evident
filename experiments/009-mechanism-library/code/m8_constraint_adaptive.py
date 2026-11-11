"""M8：约束—假设—证据状态更新与五动作选择（P1 档，**每题 2 次生成式调用封顶**）。

这个机制要回答的问题
====================
§17.27–§17.29 的三条实测把瓶颈钉在了三处：

  1. 判断不可核验（§17.27.3：70 条判断只有 3 条能逐字核验，77% 无依据，
     counter 有 17% 指向真 gold）
  2. 检查选择没有反馈（M4F 只读一次、判断一次，读完就结束，不改变读什么）
  3. 判断没有结构（每条判断孤立，不累积成「哪些约束已被覆盖、哪些还悬着」）

M8 把这三处分别对应到三个部件：

  证据闸门   判断必须带**被读函数体里逐字出现**的 evidence，否则降级 unknown
  状态机     cov(ci) / unresolved(ci) / 每函数 status + linked_cids + pause_reason
  五动作     continue / pause / switch / resume / expand，判据写死在 m8_state.py

**模型只回答两个问题，其余全是程序**

  第 1 次  把 issue 拆成若干条可复核的约束 + 选起始符号/关系/编辑假设
  第 2 次  对「已读函数体 × 约束」批量给出 support/counter/unknown + 逐字 evidence

第 2 次之后**不再调模型**：状态更新、value、动作、排序全部是 m8_state 里的纯函数。

调用预算写死，不偷偷加
====================
GEN_CALL_CAP = 2。代码里没有任何一条路径能产生第 3 次调用：每次调用都走
唯一出口 _call()，它先检查 self.gen_calls 是否已达上限，达上限直接抛异常，
而不是「多调一次也无所谓」。若两轮之后仍想要第 3 次，必须另开一个放宽预算的
对照臂（由 Lead 决定），**不得在本文件里改这个常数**。

2 次预算能触发什么、什么不可观测
-------------------------------
可触发（有真实决策后果）:

  · continue / switch / expand 在 **pre_judge** 阶段决定「读哪 K 个函数体」。
    这是唯一能改变输出质量的通道——读集合决定第 2 次判断看到什么。
  · pause 在 post_judge 阶段决定分支是否暂停，并写 pause_reason。
  · resume 在 certify 阶段对「乐观暂停」做撤销。它的两个触发源（闸门降级、
    Rule W 撤销）都在程序侧，因此 resume 在 2 次预算下**可以**被触发。

不可观测（结构上做不到，不要在报告里假装它跑通了）:

  · **判断后的二次读**：第 2 次判断之后再 continue/switch 只能读到没有判断的
    函数体，新增不了任何证据。post_judge 阶段因此**显式跳过** continue/switch，
    并在 arm_report.post_judge_skipped 里注明。真跑一遍只会在日志里堆假动作。
  · **expand 的完整价值**：post_judge 的 expand 能把新候选塞进排序池，但不可能
    让它们被判断。expand 只在 pre_judge 阶段才有全效。
  · **多轮证据收敛**：只知道「约束是否被覆盖」一个快照，不能观察
    「读到新证据后重新规划」这条闭环。

臂（同一文件，参数开关）
======================
  A0  由 ladder runner 用 BM25 序构造，不在本文件。
  A1  约束**只**用于检索重排；检查与判断与 A0 同（A0 不做检查也不做判断，
      故 A1 只花 1 次调用，零读取、零状态）。
  A2  判断 + 证据闸门 + 静态排序；**禁用全部五动作**，读取顺序固定。
  A3  A2 + continue/pause/switch；禁用 resume/expand。
  A3r CoSIL 式对照：动作只看「当前函数与 issue 的相关性」剪枝，**不看约束**。
      与 A3 调用数、读预算、闸门、排序完全相同，唯一变量是动作判据。
      A3 减 A3r 才是「约束带来的额外决策价值」。
  A4  完整五动作。

报告纪律
========
  · 不读 gold（gold 只在 evaluate.py）。
  · 每次调用、每次读取都记进 world.ledger（gen_calls / funcs_read / chars_read）。
  · 规划或判断失败**显式退回**并记 last_plan_ok / last_judge_ok，不静默。
  · 每次动作留痕（动作类型、触发依据的 cid、当时 value），见 arm_report 的
    actions 字段；另提供 dump_actions_jsonl() 把动作流水落成与 run 一一对应的
    jsonl。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m4_curaloc import REL_CONTAIN, REL_IMPORT, REL_NONE, _compact_symbol
from m8_state import (ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH, ACTIONS,
                      LEGACY_ALIAS, LINK_MODE_NAME_ONLY, LINK_MODE_THREE_WAY,
                      LINK_MODES, M8State, ST_QUEUED, VALUE_EPS, V_COUNTER,
                      V_NOT_RESPONSIBLE, V_RESPONSIBLE, V_SUPPORT, V_UNKNOWN,
                      ActionEngine, Constraint, norm_ws, tokens)
from mechanism import register
from p1_mechanism import P1Mechanism

# ---------------------------------------------------------------- 写死的预算
GEN_CALL_CAP = 2
"""每题生成式调用上限。**预注册，不得在本文件里上调**（见模块 docstring）。"""

# ---------------------------------------------------------------- 候选生成
# 2026-11-09 运行前修订（Lead 裁定，依据零调用探针 P2_file_layer_ceiling /
# P2_budget_curve 的全量读数）：
#   旧配置 F10 × by_file[:5] + pool_floor 20 → 候选中位 30 个，可达 gold 149/372
#     = 40.05%，**这是塌陷的池**：R3 每轮读 4 个，第 2 轮就读穿。
#   新配置 F15 × by_file[全部]，窗口优先 → 可达 gold 276/372 = 74.19%，
#     候选中位 197 个。
#
# 为什么**不用名锚点扩张候选集**（探针 P2_budget_curve，等预算对照）：
#   B=30  window_only 40.1%  vs  anchor_first 19.4%
#   B=200 window_only 61.3%  vs  anchor_first 47.0%
#   锚点优先把预算烧在低精度候选上（每题名锚点命中均值 180 个、兄弟路 1247 个）。
#   故锚点只能在窗口之后补充（window_first），不得前置、不得并集扩张。
CAND_MODE = "F15_all_window_first"
"""候选生成口径的**稳定标识**。必须写进每一份产物。

换过配置的读数不可直接跨批次比较：旧口径是 F10_k5（候选中位 30、可达 40.05%），
新口径可达 74.19%。报告里只允许报**差值**（A4−A2 / R3−R3s / R3p−R3pd），
绝对数只能作描述；任何「比之前高了多少」的说法都被禁止——那是可达率带来的。
"""

CAND_F_FILES = 15
"""窗口优先的文件数 F。探针 F15 相对 F10 多 13 个 gold（263→276）。"""

DESC_MAX_SYMBOLS = 50
"""第 1 次调用里最多描述多少个符号（每符号一次 signature_of，是 n_sig_reads 的来源）。

**这是一个真实限制，必须如实写进报告**：候选池有 ~197 个函数，但起点只能从
被描述的 50 个里选。故 start_symbol 的可见面 = 50/197 = 25%。
不把 197 个全描述是因为每次 signature_of 都记一次 funcs_read，197 个会把
第 1 次调用的成本抬到候选池本身那么大——那是「用成本换可达」，
而不是机制带来的可达。保持 50 与旧配置（10 文件 × 5）的提示成本可比。"""

CAND_PER_FILE = 0
"""每个文件取几个函数。0 = **不截断**（P1 权限下 by_file 可全取）。

旧值 5 是「按名次窗口截断」，探针证明它是塌陷主因：F10_k3→k_inf 从 149 涨到
263（+114 个 gold）。故新配置一律不截断。
"""

POOL_FLOOR = 20
"""候选池下限：把 BM25 全仓序前 20 名无条件并入候选。

保留理由：A2 及以上的候选宇宙不得小于 A0 的 top-10 所能触及的范围，否则
「A2 比 A0 差」里会混进「候选宇宙被自己的种子策略缩小了」这个无关因素。
新配置下它只占 197 个候选的 10%，不再是主导项。"""

READ_BUDGET = 6
"""**单轮**分支（A2–A4）最多读几个函数体。多轮分支用 per_round × rounds，
两者都不受此常量约束。"""

BODY_MAX_LINES = 60
"""单个函数体最多读多少行（与 M4F 一致）。"""

EXPAND_PER_ROUTE = 3
MAX_EXPAND_CIDS = 6
MAX_EXPAND_ADDED = 12

ANCHOR_MIN_LEN = 3
"""锚点最短长度。太短的锚点会把全仓都关联上，等于没有约束。"""

LINK_MODE = LINK_MODE_NAME_ONLY
"""全局关联模式默认值。**默认 name_only**，保证既有 A1–A4 / R3 系列读数不变（W5）。

three_way 是 S1d 新增的扩展路，由 ArmSpec.link_mode / 环境变量单独开启，
不改变任何已发布臂的行为。
"""

R_ROUNDS = 4
"""多轮臂的判断轮数。1 次拆分 + 4 轮判断 = **5 次调用**（单独计费，不与主臂混算）。

旧值 3 已作废：3 轮 × 2 读在旧候选池（30 个）上第 3 轮就读穿。新候选池中位 197 个，
4 轮 × 4 读 = 16 个函数体，占候选池 8%，不会读穿。"""

R_PER_ROUND = 4
"""每轮读几个函数体。旧值 2 是「读穿候选池」的真正卡点（见 R_ROUNDS 注释）。"""

PROP_SUPPORT = 0.35
PROP_COUNTER = 0.25
"""R3p 的证据传播权重（**本轮预注册，运行前写死，不得在 Lite 300 上调**）。

这两个数不进 M8State.value 的 W_*，它们是**选读打分的额外一项**，原因：
W_* 是预注册的排序权重，改它等于事后调参；传播必须是一个可关闭的独立通道，
否则 R3p − R3pd 无法归因。

规则（两条，均可逐条复核）:
  (a) counter 传播（减）: 同文件存在已读函数 f，其 verified_counter 的 cid 集合
      C_f 与未读候选 g 的 linked 有交，则 delta -= PROP_COUNTER * |C_f 交 linked(g)|
      理由：这条约束在同一文件的源码里已被**明确反驳**，同文件其它位置的可能性下降。
  (b) support 传播（加）: 同文件存在已读函数 f，其 verified_support 的 cid 集合
      S_f 与 linked(g) 有交，则 delta += PROP_SUPPORT * |S_f 交 linked(g)|
      理由（Lead 裁定，原设计第 ③ 步）：该约束在这片代码里被满足过，说明这个文件/
      这一族代码是本 issue 的作用域，缺陷更可能在同族的**未读**位置。

  (b) 的方向可以争论（约束已满足也可读成「不在这里」）。正因为可争论，它必须以
  可关闭的独立通道实现，由 R3p − R3pd 的读数裁定，而不是事先断言。

  「同文件」是刻意的简化：类内兄弟是同文件的严格子集，且 containment() 每次调用
  都要记一次 ledger.retrievals。这里不花那个钱，代价是粒度粗——报告里要写明。"""

REL_THRESHOLD = 0.05
"""A3r 的相关性阈值（只用于 A3r 的剪枝，不影响其他臂）。

取值依据：A3r 的 rel 是 issue 词集与函数词集的 F1 重叠（见 RelevanceEngine.rel）。
函数名词通常只有 2–3 个词，故 rel 的合理量级在 0.05–0.2；
0.05 只是「至少有一个函数级词命中 issue」的下界。与 value 权重一样，
这是**预注册**值，不在 Lite 300 上调。"""


# ---------------------------------------------------------------- 臂声明
@dataclass(frozen=True)
class ArmSpec:
    """一个臂的开关集合。**所有臂共用同一份代码**，只有这里不同。"""
    mid: str
    name: str
    judge: bool                  # 是否做第 2 次调用并装证据
    actions: tuple               # 启用的动作
    read_budget: int             # 第 1 次调用后最多读几个
    rerank: bool = False         # A1：约束只用于检索重排
    relevance_actions: bool = False   # A3r：动作判据换成 issue 相关性
    # ---- 多轮（R 系列）----
    rounds: int = 1              # 判断轮数；1 = 单轮（A1–A4 的既有语义）
    per_round: int = 2           # 每轮读几个函数体
    bm25_read: bool = False      # R3s：每轮读谁由 BM25 序决定，不看状态
    propagate: bool = False      # R3p：开启证据→未读候选的传播项
    # 2026-11-10 task-14：expand 修复只能给**新臂**用，绝不能改到 R3/R3s/R3p 的行为。
    # 验收第 5 项要求「R3 在新代码上逐题读数与旧代码逐位相同」，故做成按臂开关。
    expand_trigger: str = "never_linked"   # 旧判据，R3 系列保持
    requery: bool = False                  # by_requery 路由，R3 系列关闭
    # MAX_EXPAND_ADDED=12 是**全程总量**：多轮臂第 1 轮就会把 12 个名额用光，
    # 之后 expand 恒被 expand_added >= max 挡住 -> 池不再增长（实测 6/6 题）。
    # 置 True 表示每轮重置额度，只给 R5/R5s；R3 系列保持 False（行为不变）。
    expand_budget_per_round: bool = False
    note: str = ""


ARMS = {
    "A1": ArmSpec("A1", "约束只用检索重排", judge=False,
                  actions=(), read_budget=0, rerank=True,
                  note="检查与判断与 A0 同（A0 不做检查也不做判断），故无状态"),
    "A2": ArmSpec("A2", "约束驱动判断 + 证据闸门 + 静态排序", judge=True,
                  actions=(), read_budget=READ_BUDGET,
                  note="五动作全部禁用；读取顺序固定（起始符号后按候选序）"),
    "A3": ArmSpec("A3", "A2 + continue/pause/switch", judge=True,
                  actions=(ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH),
                  read_budget=READ_BUDGET,
                  note="禁用 resume/expand"),
    "A3r": ArmSpec("A3r", "CoSIL 式相关性剪枝（不看约束）", judge=True,
                   actions=(ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH),
                   read_budget=READ_BUDGET, relevance_actions=True,
                   note="与 A3 同调用数/读预算/闸门/排序，动作判据换成 issue 相关性"),
    "A4": ArmSpec("A4", "完整五动作", judge=True, actions=ACTIONS,
                  read_budget=READ_BUDGET,
                  note="continue/pause/switch/resume/expand 全开"),

    # ---------------------------------------------------------- 多轮臂（放宽预算）
    # **单独计费，不与 A1–A4 混算**（预注册协议 §2.4）。A1–A4 的语义一个字节都没改。
    "R3": ArmSpec("R3", "多轮证据累积（4 轮判断）", judge=True, actions=ACTIONS,
                  read_budget=READ_BUDGET, rounds=R_ROUNDS, per_round=R_PER_ROUND,
                  note="1 次拆分 + 4 轮判断，共 5 次调用；每轮由五动作选下一批"),
    "R3s": ArmSpec("R3s", "R3 的 BM25 选读对照（不看约束状态）", judge=True,
                   actions=ACTIONS, read_budget=READ_BUDGET, rounds=R_ROUNDS,
                   per_round=R_PER_ROUND, bm25_read=True,
                   note="调用数/读取数/提示结构/闸门/排序与 R3 完全一致，"
                        "唯一差别：每轮读谁由 BM25 序决定，不看约束状态。"
                        "R3 减 R3s 才是「状态驱动选读」的净价值"),
    "R3p": ArmSpec("R3p", "R3 + 证据经候选关系传播", judge=True, actions=ACTIONS,
                   read_budget=READ_BUDGET, rounds=R_ROUNDS, per_round=R_PER_ROUND,
                   propagate=True,
                   note="补原设计第 ③ 步：verified_counter / verified_support 经同文件"
                        "关系影响未读候选的选读分。R3p 减 R3 才是传播的净价值"),
    "R3pd": ArmSpec("R3pd", "R3p 的传播关闭对照", judge=True, actions=ACTIONS,
                    read_budget=READ_BUDGET, rounds=R_ROUNDS, per_round=R_PER_ROUND,
                    note="与 R3p 只差 propagate=False。R3p 减 R3pd 即传播净价值；"
                         "实现上它与 R3 同参数，保留独立臂名是为了让报告里两个差"
                         "（R3−R3s / R3p−R3pd）各自有明确的对照对象，不会混算"),
    # ---------------------------------------------------------- 5 调用臂（2026-11-10）
    # 用户确认调用上限放宽到 5 次，R3 恰好是 1 拆分 + 4 轮 = 5 次，已在预算内。
    # R5 与 R3 的**唯一差别**是 expand 触发判据已修（no_unread_linked）
    # 且新增 by_requery 路由 —— 即「证据真的能改变候选池」。
    # R3/R3s/R3p 的语义一个字节都没改，仍用于历史对照。
    "R5": ArmSpec("R5", "R3 + 修好的 expand 触发 + 约束重检索（5 次调用）", judge=True,
                  actions=ACTIONS, read_budget=READ_BUDGET, rounds=R_ROUNDS,
                  per_round=R_PER_ROUND,
                  expand_trigger="no_unread_linked", requery=True,
                  expand_budget_per_round=True,
                  note="1 次拆分 + 4 轮判断 = 5 次调用。与 R3 只差：expand 触发判据由"
                       "never_linked 改为 no_unread_linked，且启用 by_requery 路由"
                       "（用 unresolved cid 的 anchors+expected 重算 BM25，把池外函数并入）。"
                       "这是唯一让证据改变候选池的通路"),
    "R5s": ArmSpec("R5s", "R5 的 BM25 选读对照（不看约束状态）", judge=True,
                   actions=ACTIONS, read_budget=READ_BUDGET, rounds=R_ROUNDS,
                   per_round=R_PER_ROUND, bm25_read=True,
                   expand_trigger="no_unread_linked", requery=True,
                   expand_budget_per_round=True,
                   note="调用数/读取数/提示结构/闸门/排序与 R5 完全一致，"
                        "唯一差别：每轮读谁由 BM25 序决定，不看约束状态。"
                        "R5 减 R5s 才是「证据驱动搜索」的净价值"),
    # R6 已删除（2026-11-09 运行前修订，Lead 裁定）：旧候选池只有 30 个，
    # 6 轮 × 2 读必然读穿，R6 无增量信息。改由 R3 逐轮报 round_stalled 率覆盖。
}


# ---------------------------------------------------------------- A3r 专用引擎
class RelevanceEngine(ActionEngine):
    """CoSIL 式：动作只看「当前函数与 issue 的相关性」，**完全不看约束**。

    这是 A3 的对照臂。两者共用同一个 ActionEngine 骨架、同一份状态（约束仍在
    状态里，只是这里不拿来决策）、同一读预算、同一闸门、同一排序，唯一差别是
    动作判据。A3 减 A3r 才是「约束带来了额外决策价值」的读数。

    相关性定义（写死、可复核）::

        A = issue 子词集，B = 函数子词集（qname 子词 并 path 子词），**不含 body**
        rel(f) = F1(A, B) = 2 * p * r / (p + r)，p = |A 交 B| / |B|，r = |A 交 B| / |A|

    两个口径决定都必须写清楚，因为它们直接改变 A3r 的读数：

    1. 用 F1 而非 |A 交 B| / |A|：函数名只有 2–3 个子词，除以 issue 的几十个词会
       得到 0.05 以下的数，阈值将无法区分「名字完全命中」与「一个词都没命中」。
    2. **不把函数体算进 B**：若读过之后 body 参与，已读函数的 B 会变大而命中不变，
       rel 系统性下降；于是「已读的当前函数」永远比「未读的候选」低，switch 会
       无条件触发——那不是相关性判据，那是结构偏置。故 A3r 的相关性只由符号名与
       路径决定，对同一函数恒定，跨臂可比。
    """

    def __init__(self, world, state, issue_tokens, threshold=REL_THRESHOLD, **kw):
        super().__init__(world, state, **kw)
        self.issue_tokens = set(issue_tokens)
        self.threshold = threshold
        self.nrel_calls = 0
        self._rel_cache = {}

    def rel(self, key):
        """rel(f) = F1(issue 子词集, 函数子词集)。写死在 docstring 里，可逐条复核。"""
        self.nrel_calls += 1
        f = self.cands[key]
        cached = self._rel_cache.get(key)
        if cached is not None:
            return cached
        btoks = set(tokens(f.get("qname") or "")) | set(tokens(f.get("path") or ""))
        common = len(self.issue_tokens & btoks)
        if not common or not btoks or not self.issue_tokens:
            self._rel_cache[key] = 0.0
            return 0.0
        p = common / len(btoks)
        r = common / len(self.issue_tokens)
        val = 2 * p * r / (p + r)
        self._rel_cache[key] = val
        return val

    def _act_continue(self, phase):
        if not self.current or self.current not in self.cands:
            return None
        cur = self.cands[self.current]
        base = self.rel(self.current)
        pool = [k for k in self._usable()
                if self.cands[k]["path"] == cur["path"] and k != self.current
                and self.rel(k) >= max(self.threshold, base)]
        if not pool:
            return None
        pick = max(pool, key=lambda k: (self.rel(k), -self.st.funcs[k].s0_rank))
        self.current = pick
        self.st.funcs[pick].status = "queued"
        return self._rec(ACT_CONTINUE, phase, cids=[],
                         reason="same_file_relevant_unread",
                         detail={"file": cur["path"], "picked": list(pick),
                                 "rel": round(self.rel(pick), 4),
                                 "rel_current": round(base, 4)})

    def _act_pause(self, phase):
        """相关性剪枝：当前文件里已没有高于阈值的未读函数 → 剪掉该分支。"""
        if not self.current or self.current not in self.cands:
            return None
        st = self.st.funcs[self.current]
        if not st.read or st.status == "paused":
            return None
        path = self.current[0]
        bar = max(self.threshold, self.rel(self.current))
        if self.rel(self.current) < self.threshold:
            return None
        # 判据必须与 continue 用同一条 bar：否则会出现「continue 说没有可继续的
        # 函数、pause 说还有」，两个动作互相否决，循环直接卡死（既不读也不剪）。
        left = [k for k in self._unread()
                if self.cands[k]["path"] == path and k != self.current
                and self.rel(k) >= bar]
        if left:
            return None
        st.status = "paused"
        st.pause_reason = set()
        self.paused_files.setdefault(path, set()).add("__rel__")
        for k in self.cands:
            if (self.cands[k]["path"] == path and k not in self.read_keys
                    and self.st.funcs[k].status != "paused"):
                self.st.funcs[k].status = "paused"
        return self._rec(ACT_PAUSE, phase, cids=[],
                         reason="cosil_prune_no_relevant_unread_in_file",
                         detail={"file": path,
                                 "rel_current": round(self.rel(self.current), 4)})

    def _act_switch(self, phase):
        pool = [k for k in self._usable() if k != self.current]
        if not pool:
            return None
        cur_rel = self.rel(self.current) if self.current else -1.0
        best = max(pool, key=lambda k: (self.rel(k), -self.st.funcs[k].s0_rank))
        if self.rel(best) <= cur_rel + 1e-9:
            return None
        prev = self.current
        self.current = best
        self.st.funcs[best].status = "queued"
        return self._rec(ACT_SWITCH, phase, cids=[],
                         reason="strict_relevance_advantage",
                         detail={"from": list(prev) if prev else None,
                                 "to": list(best),
                                 "rel_from": round(cur_rel, 4) if prev else None,
                                 "rel_to": round(self.rel(best), 4)})


# ---------------------------------------------------------------- 解析工具
def parse_constraints(obj, issue_text):
    """把第 1 次调用的返回解析成 Constraint 列表，并**程序化校验锚点**。

    锚点校验是约束侧的「证据闸门」：anchors 必须逐字出现在 issue 原文里
    （大小写不敏感、去空白）。模型编出来的锚点会被丢掉并计数——否则 linked
    会变成模型幻觉的下游，整条状态机就是在拿幻觉做状态。
    """
    out, rejected = [], []
    if not isinstance(obj, dict):
        return out, rejected
    raw = obj.get("constraints")
    if not isinstance(raw, list):
        return out, rejected
    iss = norm_ws(issue_text).lower()
    n = 0
    for c in raw:
        if not isinstance(c, dict):
            continue
        n += 1
        cid = str(c.get("cid") or ("C%d" % n)).strip() or ("C%d" % n)
        anchors = c.get("anchors")
        if isinstance(anchors, str):
            anchors = [anchors]
        if not isinstance(anchors, list):
            anchors = []
        keep, drop = [], []
        for a in anchors:
            al = str(a).strip()
            if len(al) < ANCHOR_MIN_LEN:
                drop.append(al)
                continue
            if norm_ws(al).lower() not in iss:
                drop.append(al)
                continue
            if al not in keep:
                keep.append(al)
        for d in drop:
            rejected.append({"cid": cid, "anchor": d,
                             "reason": "not_in_issue_or_too_short"})
        out.append(Constraint(
            cid=cid,
            trigger=str(c.get("trigger") or "").strip(),
            actual=str(c.get("actual") or "").strip(),
            expected=str(c.get("expected") or "").strip(),
            anchors=keep,
            source_span=str(c.get("source_span") or "").strip(),
        ))
    return out, rejected


def parse_judgments(obj, fmap, cmap):
    """解析第 2 次调用的 judgments。返回 (judgments, rejected)。"""
    out, rej = [], []
    if not isinstance(obj, dict):
        return out, rej
    for j in (obj.get("judgments") or []):
        if not isinstance(j, dict):
            rej.append({"raw": str(j)[:80], "reason": "not_dict"})
            continue
        fk = str(j.get("f") or "").strip()
        ck = str(j.get("c") or j.get("cid") or "").strip()
        v = str(j.get("verdict") or "").strip().lower()
        f = fmap.get(fk)
        cid = cmap.get(ck)
        if f is None:
            rej.append({"f": fk, "c": ck, "reason": "unknown_function_ref"})
            continue
        if cid is None:
            rej.append({"f": fk, "c": ck, "reason": "unknown_constraint_ref"})
            continue
        # 旧拼写 support/counter 按新语义解释：回放旧产物 / 旧桩时必须能通过，
        # 否则每一条判断都会被判 bad_verdict，闸门统计会瞬间变成 0/0。
        raw_v = v
        v = LEGACY_ALIAS.get(v, v)
        if v not in (V_RESPONSIBLE, V_NOT_RESPONSIBLE, V_UNKNOWN):
            rej.append({"f": fk, "c": ck, "reason": "bad_verdict"})
            continue
        out.append({"func": f, "cid": cid, "verdict": v,
                    "raw_verdict": raw_v,
                    "evidence": str(j.get("evidence") or "")})
    return out, rej


# ---------------------------------------------------------------- 机制主体
class M8Mechanism(P1Mechanism):
    """约束—证据状态更新 + 五动作选择的实现。臂由子类的 ARM 常量选择。"""

    ARM = "A4"

    def __init__(self):
        spec = ARMS[self.ARM]
        super().__init__(
            # 注册 id 加 M8 前缀：mechanism.py 已警告 A0/A1/A2 是**算法层**的实验名
            # （§17.16–§17.17），裸 A1 会与那组名字永久混淆。臂名本身仍记在
            # self.arm / 报告字段 arm 里，为 "A1".."A4"。
            mid="M8" + spec.mid,
            name=spec.name,
            paper="M8（本框架自研，无对应论文）",
            stage="S4",
            calls="generative",
            tier="P1",
            fidelity="F3",
            kept=("约束拆分", "证据闸门", "证据状态更新", "五动作选择", "程序化排序"),
            dropped=(),
            note=spec.note + ("（生成式调用上限 %d 次/题）" % GEN_CALL_CAP),
            params={
                "gen_call_cap": 1 + max(1, int(spec.rounds)),
                "rounds": spec.rounds,
                "per_round": spec.per_round,
                "bm25_read": spec.bm25_read,
                "propagate": spec.propagate,
                "multi_round": spec.rounds > 1,
                "cand_mode": CAND_MODE,
                "link_mode": LINK_MODE,
                "cand_f_files": CAND_F_FILES,
                "cand_per_file": CAND_PER_FILE,
                "pool_floor": POOL_FLOOR,
                "read_budget": spec.read_budget,
                "body_max_lines": BODY_MAX_LINES,
                "actions": list(spec.actions),
                "relevance_actions": spec.relevance_actions,
                "expand_per_route": EXPAND_PER_ROUTE,
                "max_expand_cids": MAX_EXPAND_CIDS,
                "max_expand_added": MAX_EXPAND_ADDED,
                "anchor_min_len": ANCHOR_MIN_LEN,
                "rel_threshold": REL_THRESHOLD,
                "verdict_semantics": "v2_responsible",
                "value_weights": {"responsible": 1.0, "unresolved_linked": 0.5,
                                  "not_responsible": -1.0, "s0": 0.1},
                "rank_keys": ["-|verified_responsible|",
                              "+|verified_not_responsible|",
                              "-|unresolved_linked|", "+s0_rank"],
            })

        self.arm = spec.mid

        # 运行期状态（每次 run_world 重置）
        self.world = None
        self.caller = None          # 自定义调用器（自查用）；None 表示真调 LLM
        self.gen_calls = 0
        self.last_plan_ok = None
        self.last_judge_ok = None
        self.last_plan = None
        self.last_constraints = None
        self.last_anchor_rejected = None
        self.last_judgments = None
        self.last_judge_rejected = None
        self.last_downgraded = None
        self.last_retracted = None
        self.last_actions = None
        self.last_state = None
        self.last_arm_report = None
        self.last_prompt_chars = {"call1": 0, "call2": 0}

    # ---------------------------------------------------------- 调用封装
    @property
    def call_cap(self):
        """本臂的调用上限 = 1 次拆分 + rounds 次判断。

        A1–A4 的 rounds=1，故 cap 恒为 2，与既有口径逐字节一致；
        R3 是 1+3=4，R6 是 1+6=7。**臂之间调用数不同，因此单独计费、不与主臂混算**
        （预注册协议 §2.4）。常量 GEN_CALL_CAP 仍是主臂的预注册值，未被改写。
        """
        return 1 + max(1, int(ARMS[self.ARM].rounds))

    def _call(self, prompt, max_tokens, tag):
        """唯一允许的模型调用出口。call_cap 在这里强制执行。"""
        cap = self.call_cap
        if self.gen_calls >= cap:
            raise RuntimeError(
                "%s 触发生成式调用上限 %d（tag=%s，臂 %s）。上限是 1+rounds，"
                "由 ArmSpec 预注册，不得在运行中放宽。"
                % (self.mid, cap, tag, self.ARM))
        self.last_prompt_chars[tag] = len(prompt)
        self.gen_calls += 1
        if self.caller is not None:
            obj, usage = self.caller(prompt, max_tokens=max_tokens)
        else:
            from llm import call_json
            obj, usage = call_json(prompt, max_tokens=max_tokens)
        usage = usage or {}
        self.world.ledger.add(
            gen_calls=1,
            gen_prompt_tokens=usage.get("prompt_tokens", 0),
            gen_output_tokens=usage.get("completion_tokens", 0))
        return obj, usage

    # ---------------------------------------------------------- 第 1 次调用
    def split_and_plan(self, world, text, cand_files):
        """一次调用同时产出：约束列表 + 起始符号 + 关系 + 编辑假设。

        为什么合成一次：预算只有 2 次。约束与规划都需要理解同一段 issue，
        拆成两次就是把一半预算花在理解同一段文字上。
        """
        desc, idx, n = [], {}, 0
        for path in cand_files:
            for f in world.by_file(path):
                if n >= DESC_MAX_SYMBOLS:
                    break
                n += 1
                key = "S%d" % n
                idx[key] = f
                desc.append("[%s] %s" % (key, _compact_symbol(world, f)))
            if n >= DESC_MAX_SYMBOLS:
                break

        prompt = (
            "你是仓库级缺陷定位的分析器。请从 issue 中拆出**可逐条复核的约束**，"
            "并做一次定位规划。约束是「修复前代码必须满足什么、修复后必须变成什么」，"
            "不是对缺陷位置的主观猜测。\n\n"
            "1. constraints：2 到 5 条。每条包含\n"
            "   cid     约束编号，用 C1、C2……\n"
            "   trigger  在什么条件下这条约束适用\n"
            "   actual   修复前代码的行为\n"
            "   expected 修复后应有的行为\n"
            "   anchors  从 **issue 原文**里逐字摘出的代码标识符（函数名、类名、"
            "属性名、文件名、点号路径），用于把约束关联到候选符号。anchor 必须是 "
            "issue 里真的出现过的字符串，不得改写、不得臆造。至少 1 个。\n"
            "   source_span  issue 中被引用的原始片段\n"
            "2. start_symbol：最可能包含缺陷的候选符号编号（如 S3）\n"
            "3. relation：从该起始符号继续检查时的关系，contain / import / none\n"
            "4. edit_hypothesis：一句话描述可能的修改\n\n"
            "只输出 JSON：\n"
            '{"constraints":[{"cid":"C1","trigger":"...","actual":"...",'
            '"expected":"...","anchors":["foo.bar"],"source_span":"..."}],'
            '"start_symbol":"S3","relation":"contain","edit_hypothesis":"..."}\n\n'
            "## issue\n" + text[:3000] + "\n\n"
            "## 候选符号（紧凑描述）\n" + "\n".join(desc)
        )
        obj, usage = self._call(prompt, max_tokens=700, tag="call1")
        cons, rejected = parse_constraints(obj, text)
        self.last_anchor_rejected = rejected
        if not cons:
            return None, idx, rejected
        o = obj or {}
        start = str(o.get("start_symbol") or "").strip()
        rel = str(o.get("relation") or "").strip().lower()
        if rel not in (REL_CONTAIN, REL_IMPORT, REL_NONE):
            rel = REL_NONE
        hyp = str(o.get("edit_hypothesis") or "").strip()
        plan = {"start": idx.get(start), "start_key": start,
                "relation": rel, "hypothesis": hyp}
        self.last_constraints = cons
        return plan, idx, rejected

    # ---------------------------------------------------------- 第 2 次调用
    def judge(self, world, cons, read_keys, eng, hypothesis):
        """一次批量判断：K 个函数体 × N 条约束 → 判断 + 逐字 evidence。

        **不要模型给排序。** 排序是程序的职责（M8State.rank）。把排序交给模型
        等于把「证据状态」降级成「一次重排」，机制会退化成 M4F。

        A2 及以上的提示完全相同（A3r 也一样），否则臂间差异会混入提示差异。
        """
        fmap, blocks = {}, []
        for i, k in enumerate(read_keys, 1):
            f = eng.cands[k]
            # **复用已读到的原文**，不重读。重读会：① 让 ledger.funcs_read 翻倍，
            # 把机制的成本记成两倍；② 让「模型看到的」与「闸门核验的」变成两次
            # 独立读取，闸门核验的就不再是模型真正看到的那一份。
            body = eng.st.funcs[k].body_raw
            if not body:
                body = world.read_function(f, max_lines=BODY_MAX_LINES)
            if not body:
                continue
            fid = "F%d" % i
            fmap[fid] = f
            blocks.append("[%s] path=%s symbol=%s lines=%s-%s\n%s\n%s\n%s" % (
                fid, f["path"], f["qname"], f["start"], f["end"], BODY_OPEN,
                body, BODY_CLOSE))
        if not blocks:
            return None, None, {}, {}

        cmap, clines = {}, []
        for i, c in enumerate(cons, 1):
            key = "C%d" % i
            cmap[key] = c.cid
            clines.append(
                "[%s] cid=%s\n  trigger: %s\n  actual: %s\n  expected: %s\n"
                "  anchors: %s" % (key, c.cid, c.trigger, c.actual, c.expected,
                                   ", ".join(c.anchors) if c.anchors else "(无)"))

        rnd = getattr(self, "_judge_round", 1)
        n_rounds = getattr(self, "_judge_rounds", 1)
        round_line = ""
        if n_rounds > 1:
            prev = getattr(self, "_round_brief", "")
            round_line = (
                "【这是第 %d/%d 轮检查。前面的轮次已经检查过其它函数。】\n"
                "已形成的证据摘要（由程序统计，不是模型产出）：\n%s\n"
                "请**只**针对本轮给出的函数体作答，不要重复前面的判断。\n\n"
                % (rnd, n_rounds, prev or "(首轮，无既有证据)"))

        prompt = (
            round_line +
            "你是仓库级缺陷定位的审查器。下面给出 issue、若干条**约束**、"
            "以及若干**真实函数体**。请对每个（函数体, 约束）对给出判断。\n\n"
            "verdict 只能是（判定标准是**源码实际行为**，不是「有没有冲突」）：\n"
            "  responsible     = 该函数体的源码**实际行为与 expected 不符**，"

            "                    即这里就是要改的位置。只有当你能从源码读出"

            "                    「当前行为确实不是 expected 要的样子」时才用它。\n"
            "  not_responsible = 该函数体的源码**实际行为与 expected 一致**，"

            "                    即这里已经是对的、不用改。\n"
            "  unknown         = 仅凭这段源码无法判断它是否符合 expected。\n\n"
            "重要：一个函数体与这条约束**相关**、出现了相关符号，"

            "**不等于** responsible。大多数相关函数应是 not_responsible 或 unknown，"

            "responsible 应当极少。不要为了「有输出」而把相关当成 responsible。\n\n"
            "evidence 的硬性要求（这条会被程序逐字核验）：\n"
            "  判 responsible 或 not_responsible 时，evidence 必须是**该函数体里"
            "原样出现的一小段代码**（直接复制，不要改写、不要加行号、不要翻译、"
            "不要概括），且它应当能支撑你的 verdict 判断。"
            "核验不通过时该判断会被降级为 unknown 并计入统计。\n"
            "  判 unknown 时 evidence 留空。\n\n"
            "**完整性要求（硬性）**：上面给出了 K 个函数体与 N 条约束，"
            "你必须对**每一个** (F, C) 组合都给出判断，共 K x N 条。"
            "**漏答任何一个组合，本次判定整体作废。**"
            "不要挑几个最有把握的说，不要省略、不要合并同类项。\n\n"
            "只输出 JSON。顶层必须是**对象**（以 { 开头），不要用数组 [] 包裹。"
            "judgments 数组长度必须正好等于 K x N，"
            "每个 (f, c) 组合恰好出现一次：\n"
            '{"judgments":['
            '{"f":"F1","c":"C1","verdict":"responsible","evidence":"..."},'
            '{"f":"F1","c":"C2","verdict":"unknown","evidence":""},'
            '{"f":"F2","c":"C1","verdict":"not_responsible","evidence":"..."},'
            '{"f":"F2","c":"C2","verdict":"unknown","evidence":""}'
            ']}\n'
            "（上面只是**格式示例**，条数按实际 K x N 补全。"
            "不要把示例里的条目重复输出，不要输出说明文字。）\n\n"
            "## issue\n" + (getattr(self, "_issue_text", "") or "")[:2000] + "\n\n"
            "## 编辑假设\n" + (hypothesis or "(无)") + "\n\n"
            "## 约束\n" + "\n".join(clines) + "\n\n"
            "## 已读函数体\n" + "\n\n".join(blocks)
        )
        # 2026-11-10 Lead 批准 1200 -> 2000：18 对 x 约 60 token/条 ≈ 1100，
        # 原本贴着 1200 边界（实测 14182 在 out_tok=1191 处截断）。
        # 这不是「让它答更多」，是**排除截断这个混淆因素**。
        obj, usage = self._call(prompt, max_tokens=2000, tag="call2")
        js, rej = parse_judgments(obj, fmap, cmap)
        return js, rej, fmap, usage

    # ---------------------------------------------------------- 起点统计
    def start_record(self, world, plan, allf):
        """输出起点的**位置信息**，不读 gold。

        契约：本函数只描述「起点在哪」，判「起点对不对」由评测端 join gold。
        机制侧不许知道 gold，否则任何起点统计都会变成 oracle 泄漏。

        给出三个量（Lead 2026-11-09 要求）:
          rank_global   起点在**全仓函数序**中的名次（1-based）
          file_s0_rank  起点所在文件在 S0 文件序中的名次
          in_file_rank  起点在其文件内的名次
        """
        start = plan.get("start") if plan else None
        if not start:
            return {"path": None, "qname": None, "rank_global": None,
                    "file_s0_rank": None, "in_file_rank": None,
                    "start_key": (plan or {}).get("start_key")}
        path, qn = start["path"], start["qname"]
        rank_global = None
        for i, f in enumerate(allf, 1):
            if f["path"] == path and f["qname"] == qn:
                rank_global = i
                break
        s0 = getattr(world, "s0_rank_of", None) or {}
        return {
            "path": path,
            "qname": qn,
            "rank_global": rank_global,
            "file_s0_rank": s0.get(path) if isinstance(s0, dict) else None,
            "in_file_rank": start.get("in_file_rank"),
            "start_key": plan.get("start_key"),
        }

    # ---------------------------------------------------------- 候选构造
    def build_candidates(self, world):
        """候选生成：**窗口优先**（window_first），返回 (cand_files, seeds, allf)。

        规则（与探针 window_first 同构，逐条可复核）:
          1. 取全仓函数序里最先出现的 CAND_F_FILES=15 个**文件**（窗口）
          2. 每个窗口文件取其**全部**函数（CAND_PER_FILE=0 表示不截断）
          3. **不并集锚点、不前置锚点**（探针等预算证明锚点路全面更差：
             B=30 时 19.4% vs 40.1%，B=200 时 47.0% vs 61.3%）

        锚点的位置：只用于 linked 关联与 expand 的一路，**不用来生成候选**。
        这样「候选来自窗口」与「绑定来自锚点」两件事分开，出问题时能归因到具体一侧。

        与 M4 的共同点只有「按 s0 文件序取前 F 个文件」；M4 的 by_file[:3] 是本实现
        自己的截断，探针已证明它是 L3 塌陷主因（F10_k3→k_inf 149→263 个 gold）。
        """
        allf = world.all_functions()
        if not allf:
            return [], [], []
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= CAND_F_FILES:
                break
        seeds = []
        for p in files:
            fs = world.by_file(p)
            seeds.extend(fs if CAND_PER_FILE <= 0 else fs[:CAND_PER_FILE])
        return files, seeds, allf

    # ---------------------------------------------------------- A1
    def _run_a1(self, world, text, budget, allf):
        """A1：约束**只**用于检索重排。零读取、零判断、零状态。

        候选宇宙固定为 U_200（与 A0 相同），只换排序键，这样 A1 减 A0 的差
        就是「约束重排」这一项本身。
        """
        cons = self.last_constraints or []

        def score(f):
            q = (f.get("qname") or "").lower()
            p = (f.get("path") or "").lower()
            exact = near = 0
            for c in cons:
                for a in c.anchors:
                    al = str(a).strip().lower()
                    if not al:
                        continue
                    if q == al or q.endswith("." + al) or q.endswith("_" + al):
                        exact += 1
                    elif al in q or al in p:
                        near += 1
            return (-exact, -near, f.get("s0_rank", 10 ** 9))

        out = sorted(allf[:200], key=score)[:budget]
        self.last_arm_report = {
            "arm": "A1",
            "note": ARMS["A1"].note,
            "gen_calls": self.gen_calls,
            "gen_call_cap": GEN_CALL_CAP,
            "plan_ok": True,
            "judge_ok": None,
            "n_constraints": len(cons),
            "n_anchor_rejected": len(self.last_anchor_rejected or []),
            "n_read": 0,
            "n_body_reads": 0,
            "n_sig_reads": world.ledger.funcs_read,
            "n_judgments": 0,
            "n_downgraded": 0,
            "actions": [],
            "action_counts": {a: 0 for a in ACTIONS},
            "downgraded": [],
            "retracted": [],
            "state_stats": {"note": "A1 不产生状态"},
            "ranked": [[f["path"], f["qname"]] for f in out],
        }
        return [(f["path"], f["qname"]) for f in out]

    # ---------------------------------------------------------- A2+
    def _run_ladder(self, world, q_terms, text, budget, plan):
        """A2 / A3 / A3r / A4 的共同主流程。臂之间只差动作集合与判据。

        **budget 参数必须传到实际读预算**。早期实现只读 spec.read_budget（A2 固定
        为 6），调用方传的 budget 形同虚设，导致 K=8 / K=15 与 K=6 读数完全相同。
        现用 dataclasses.replace 生成一次性副本，不动全局 ARMS 表。
        """
        import dataclasses as _dc
        spec = _dc.replace(ARMS[self.ARM], read_budget=int(budget))
        cons = self.last_constraints or []
        _files, seeds, _lan_allf = self.build_candidates(world)
        allf = _lan_allf

        st = M8State(cons, link_mode=LINK_MODE)
        reader = (lambda f: world.read_function(f, max_lines=BODY_MAX_LINES))
        kw = dict(world=world, state=st, enable=spec.actions, reader=reader,
                  expand_per_route=EXPAND_PER_ROUTE,
                  max_expand_cids=MAX_EXPAND_CIDS,
                  max_expand_added=MAX_EXPAND_ADDED,
                  expand_trigger=spec.expand_trigger,
                  requery_enabled=spec.requery)
        if spec.relevance_actions:
            eng = RelevanceEngine(issue_tokens=tokens(text), **kw)
        else:
            eng = ActionEngine(**kw)

        eng.add_many(seeds)
        eng.add_many(allf[:POOL_FLOOR])

        start = plan.get("start")
        start_key = (start["path"], start["qname"]) if start else None
        if start_key and start_key not in eng.cands:
            eng.add(start)
        if start_key is None or start_key not in eng.cands:
            start_key = min(eng.cands, key=lambda k: st.funcs[k].s0_rank)
        eng.current = start_key

        # ---------- 读取阶段 ----------
        # 三臂的读**数**必须相同，否则 A2/A3/A4 的差异会混进「读得多与少」。
        # 落实方式：先让动作引擎跑到读满，再用候选序兜底补齐（补齐记在
        # report 的 read_fallback_n 里，可复核）。
        eng.read_now(start_key)
        if spec.actions:
            # 已经读了 start_key 一个，故上限减去 1，否则总数会变成 budget+1
            eng.run("pre_judge", max_reads=max(0, spec.read_budget - 1))
        before_fill = len(eng.read_keys)
        if len(eng.read_keys) < spec.read_budget:
            order = [start_key] + [k for k in eng.cands if k != start_key]
            for k in order:
                if len(eng.read_keys) >= spec.read_budget:
                    break
                eng.read_now(k)
        read_fallback_n = len(eng.read_keys) - before_fill
        read_keys = list(eng.read_seq)

        # ---------- 第 2 次调用 ----------
        self.last_judge_ok = None
        judgments = []
        if spec.judge and read_keys:
            js, rej, fmap, usage = self.judge(world, cons, read_keys, eng,
                                              plan.get("hypothesis"))
            self.last_judge_rejected = rej
            if js is None:
                self.last_judge_ok = False
            elif not js:
                # **关键修复**（2026-11-10）：JSON 解析出来了，但没映射到任何
                # (函数, 约束) 对 —— 这不是「模型判了 unknown」，是**测量失败**。
                # 此前这里置 True，导致 n_judged=0 被当成「模型在该位置没判出」，
                # 已经把「工具失败」伪装成「模型行为」三次（S2e FAILED、substring、
                # 位置实验 C 组 75% 解析失败）。
                # 现在一律判 False：上层据此把该题标为无效，不进分母。
                self.last_judge_ok = False
            else:
                self.last_judge_ok = True
                judgments = js
                for j in js:
                    k = (j["func"]["path"], j["func"]["qname"])
                    # 传**原始**函数体：闸门大小写敏感，不能用 body_norm 小写副本
                    st.install(j["func"], j["cid"], j["verdict"], j["evidence"],
                               eng.st.funcs[k].body_raw)
        self.last_judgments = judgments

        # ---------- 第 2 次之后：全部是程序 ----------
        if spec.actions:
            eng.run("post_judge", max_reads=0)
        st.certify()
        self.last_downgraded = list(st.downgraded)
        self.last_retracted = list(st.retracted)
        if spec.actions:
            eng.resume_pass()

        # ---------- 排序 ----------
        ranked = st.rank(list(eng.cands))[:budget]
        self.last_state = st
        rep = eng.finish_report()
        rep.update({
            "arm": self.ARM,
            "cand_mode": CAND_MODE,
            "start_record": self.start_record(world, plan, _lan_allf),
            "note": spec.note,
            "gen_calls": self.gen_calls,
            "gen_call_cap": self.call_cap,
            "plan_ok": True,
            "judge_ok": self.last_judge_ok,
            "n_constraints": len(cons),
            "n_anchor_rejected": len(self.last_anchor_rejected or []),
            "anchor_rejected": (self.last_anchor_rejected or [])[:12],
            "n_judgments": len(judgments),
            "n_judge_rejected": len(self.last_judge_rejected or []),
            "judge_rejected": (self.last_judge_rejected or [])[:12],
            "downgraded": self.last_downgraded,
            "n_downgraded": len(self.last_downgraded),
            "retracted": self.last_retracted,
            "n_retracted_cids": sum(len(r["cids"]) for r in self.last_retracted),
            "state_stats": st.stats(),
            "h1": st.h1_metrics(seed=0),
            "read_keys": [list(k) for k in read_keys],
            # 成本归因必须分开写，否则 ledger.funcs_read 会被读成「读了 50 个函数体」：
            # n_sig_reads   第 1 次调用的紧凑描述（每个种子 1 次 signature_of，
            #               P1World 把 signature_of 记为一次 funcs_read）
            # n_body_reads  真正送进第 2 次判断的完整函数体
            "n_body_reads": len(read_keys),
            "read_fallback_n": read_fallback_n,
            "n_sig_reads": max(0, world.ledger.funcs_read - len(read_keys)),
            "actions": eng.log,
            "ranked": [list(k) for k in ranked],
        })
        if spec.relevance_actions:
            rep["rel_threshold"] = REL_THRESHOLD
            rep["n_rel_calls"] = eng.nrel_calls
        self.last_arm_report = rep
        self.last_actions = eng.log
        return [(k[0], k[1]) for k in ranked]

    # ---------------------------------------------------------- R3p 传播项
    def _make_propagator(self, st, eng):
        """构造证据传播项。返回 fn(key) -> delta；只对**未读**候选非零。

        规则写死（见 PROP_SUPPORT / PROP_COUNTER 的 docstring）:
          delta(g) = +PROP_SUPPORT * |S_f 交 linked(g)|      （同文件 verified_support）
                     -PROP_COUNTER * |C_f 交 linked(g)|      （同文件 verified_counter）
          f 遍历**已读**函数且与 g 同文件。

        为什么只对未读生效：已读函数的分数已在上一轮定过，再改会让动作日志
        无法解释「这一轮为什么换了人」。已读的一律 delta=0，日志里可复核。
        """
        def delta(key):
            if key in eng.read_keys:
                return 0.0
            path = key[0]
            g_linked = st.funcs[key].linked
            if not g_linked:
                return 0.0
            d = 0.0
            for k2, st2 in st.funcs.items():
                if k2 == key or k2[0] != path or not st2.read:
                    continue
                sup = st2.verified[V_SUPPORT]
                cnt = st2.verified[V_COUNTER]
                if sup:
                    d += PROP_SUPPORT * len(sup & g_linked)
                if cnt:
                    d -= PROP_COUNTER * len(cnt & g_linked)
            return d
        return delta

    def _prop_pick(self, st, eng, rnd):
        """R3p 的选读：在**全未读池**里按 value + 传播增量 取最高者。

        与 continue 的差别（这正是 R3p 存在的理由）:
          continue 的池 = 未读 ∩ 未暂停 ∩ linked 到 unresolved
          传播增量只对「linked 到已 settled 的 cid」非零
        两个集合**交集恒为空**，所以传播项挂在 score() 上对 continue 永远无效
        （这是实测出来的，不是推测）。R3p 因而必须有一条自己的选读路径：
        池放宽到全未读，让传播项真正参与比较。

        产物与 continue 同形（phase=multi_round, action=continue），
        reason 里标 prop，便于在动作日志里把 R3p 与 R3 逐条对齐。
        """
        pool = [k for k in eng._usable() if k != eng.current]
        if not pool:
            return None
        base = {k: st.value(k, eng.layer) for k in pool}
        delta = {k: eng._propagator(k) for k in pool}
        best = max(pool, key=lambda k: (base[k] + delta[k],
                                        -eng.st.funcs[k].s0_rank))
        # 只在「最优者确实由传播项推上来」时才接管；否则交回普通动作引擎。
        # 判据：传播增量非零，且 (value+增量) 高于纯 value 的最优者，
        # 即传播确实改变了 argmax —— 这才能让 R3p 与 R3 的读数真正可比。
        pure = max(pool, key=lambda k: (base[k], -eng.st.funcs[k].s0_rank))
        if delta[best] == 0.0:
            return None
        if base[best] + delta[best] <= base[pure] + VALUE_EPS and best == pure:
            return None
        prev = eng.current
        eng.current = best
        eng.st.funcs[best].status = ST_QUEUED
        rec = eng._rec(ACT_CONTINUE, "multi_round",
                       cids=sorted(eng.st.funcs[best].linked),
                       reason="propagation_weighted_pick",
                       detail={"from": list(prev) if prev else None,
                               "to": list(best),
                               "base_value": round(base[best], 6),
                               "prop_delta": round(delta[best], 6),
                               "score": round(base[best] + delta[best], 6),
                               "in_continue_pool": bool(
                                   eng.st.funcs[best].linked
                                   & set(st.unresolved(eng.layer)))})
        rec["round"] = rnd
        return rec

    # ---------------------------------------------------------- 多轮驱动
    def _run_rounds(self, world, q_terms, text, budget, plan):
        """R3 / R3s / R3p / R3pd / R6 的主循环。

        一轮 = 动作引擎选下一批（per_round 个）→ 读 → 批量判断（1 次调用）
              → 由程序更新状态 →（下一轮）

        与单轮主流程（A2–A4）的关系：**共用同一个 ActionEngine、同一个
        M8State、同一个闸门、同一个排序**。差别只有两点：
          1. 判断被拆成 rounds 次，每轮只喂新读到的函数体；
          2. 每轮之间用状态改变下一轮的读序（R3s 例外，它用 BM25 序）。

        第 2 次之后的所有决策仍然**全部是程序**，模型每轮只回答
        「这批函数体与这些约束是什么关系」，不回答「接下来读谁」。
        """
        spec = ARMS[self.ARM]
        cons = self.last_constraints or []
        _files, seeds, allf = self.build_candidates(world)
        rounds = max(1, spec.rounds)
        per_round = max(1, spec.per_round)
        self._judge_rounds = rounds

        st = M8State(cons, link_mode=LINK_MODE)
        reader = (lambda f: world.read_function(f, max_lines=BODY_MAX_LINES))
        kw = dict(world=world, state=st, enable=spec.actions, reader=reader,
                  expand_per_route=EXPAND_PER_ROUTE,
                  max_expand_cids=MAX_EXPAND_CIDS,
                  max_expand_added=MAX_EXPAND_ADDED,
                  # 2026-11-10 task-14：按臂传入 expand 判据与 requery 开关。
                  # R3/R3s/R3p 用 ArmSpec 默认值（旧行为），R5/R5s 用修复后的值。
                  expand_trigger=spec.expand_trigger,
                  requery_enabled=spec.requery)
        eng = ActionEngine(**kw)
        if spec.propagate:
            eng.set_propagator(self._make_propagator(st, eng))

        eng.add_many(seeds)
        eng.add_many(allf[:POOL_FLOOR])

        start = plan.get("start")
        start_key = (start["path"], start["qname"]) if start else None
        if start_key and start_key not in eng.cands:
            eng.add(start)
        if start_key is None or start_key not in eng.cands:
            start_key = min(eng.cands, key=lambda k: st.funcs[k].s0_rank)
        eng.current = start_key

        bm25_order = ([(f["path"], f["qname"]) for f in allf]
                      if spec.bm25_read else [])

        round_recs, all_judgments = [], []
        self.last_judge_ok = None

        for r in range(1, rounds + 1):
            # before/after **必须用同一层（certified）**，否则 delta 混了
            # 「本轮新增证据」与「闸门/ Rule W 撤销」两种效应，无法复核。
            st.certify()
            before_unres = set(st.unresolved("certified"))
            before_read = len(eng.read_keys)
            acts_this_round = []
            stalled_reason = ""
            # 2026-11-10 新增：记录本轮 expand/requery 对**候选池**的增量。
            # 这是缺陷 B（证据无法改变候选池）被修好的直接证据。
            n_cand_before = len(eng.cands)
            requery_before = eng.requery_added
            if spec.expand_budget_per_round:
                # 每轮重置 expand 额度与「已试过的 cid」，否则第 1 轮用光后
                # 后续轮次 expand 恒被挡（实测 6/6 题候选池不增长）。
                eng.expand_added = 0
                eng.expand_exhausted = set()

            # ---------- 选本轮的读集合 ----------
            if spec.bm25_read:
                picked = []
                for k in bm25_order:
                    if len(picked) >= per_round:
                        break
                    if k in eng.read_keys or k not in eng.cands:
                        continue
                    picked.append(k)
                for k in picked:
                    eng.read_now(k)
                if picked:
                    eng.current = picked[-1]
                stalled_reason = ("bm25_read_mode: 读序由全仓 BM25 序决定，"
                                  "动作引擎不参与选读")
            elif spec.bm25_read:
                pass   # R3s：读集合已由上面的 BM25 序决定，动作引擎不参与选读
            else:
                if not eng.read_keys:
                    eng.read_now(eng.current)
                for _ in range(eng.max_steps):
                    if len(eng.read_keys) - before_read >= per_round:
                        break
                    if spec.propagate and eng._propagator is not None:
                        # ---------- R3p 选读 ----------
                        # **必须单独一条选读路径**，不能只把传播项挂进 score()。
                        # 原因（实测）：continue 的池是「未读 ∩ 已暂停排除 ∩
                        # linked 到 unresolved」，而传播项只可能对「linked 到
                        # 已 settled 的 cid」非零 —— 两者交集恒为空，
                        # 于是传播项结构上不可能影响 continue。
                        # 这里让传播项直接参与选读：在同文件未读候选里，取
                        # 预注册 value + 传播增量 最高者。若增量全为 0，
                        # 行为与 R3 逐位相同（V8b 因此仍成立）。
                        rec = self._prop_pick(st, eng, r)
                        if rec is None:
                            rec = eng._one("multi_round")
                    else:
                        rec = eng._one("multi_round")
                    if rec is None:
                        break
                    rec["seq"] = len(eng.log) + 1
                    rec["round"] = r
                    eng.log.append(rec)
                    acts_this_round.append(rec)
                    if eng.current and eng.current not in eng.read_keys:
                        eng.read_now(eng.current)
                if len(eng.read_keys) - before_read < per_round:
                    # 动作引擎给不够时用 BM25 序兜底，**保证 R3 与 R3s 读函数数相等**。
                    # 这是刻意让两臂在同预算下可比，而不是让 R3 少读几个。
                    for k in (bm25_order or
                              [(f["path"], f["qname"]) for f in allf]):
                        if len(eng.read_keys) - before_read >= per_round:
                            break
                        if k in eng.read_keys or k not in eng.cands:
                            continue
                        eng.read_now(k)
                    stalled_reason = "action_engine_short_filled_by_bm25"
                elif not acts_this_round:
                    stalled_reason = "bm25_fill_only_no_action"

            read_this_round = list(eng.read_seq[before_read:])

            # ---------- 本轮判断（1 次调用） ----------
            self._judge_round = r
            rnd_ok = None
            rnd_js = []
            if read_this_round:
                self._round_brief = self._brief(st, cons)
                js, rej, fmap, usage = self.judge(world, cons, read_this_round,
                                                  eng, plan.get("hypothesis"))
                self.last_judge_rejected = rej
                if js is None:
                    rnd_ok = False
                else:
                    rnd_ok = True
                    rnd_js = js
                    for j in js:
                        k = (j["func"]["path"], j["func"]["qname"])
                        st.install(j["func"], j["cid"], j["verdict"],
                                   j["evidence"], eng.st.funcs[k].body_raw)
                all_judgments.extend(rnd_js)

            # ---------- 回合收尾：pause / 结算 / resume ----------
            if spec.actions and read_this_round:
                eng.run("post_judge", max_reads=0)
            st.certify()
            if spec.actions:
                eng.resume_pass()
            if rnd_ok is not None:
                self.last_judge_ok = rnd_ok

            after_unres = set(st.unresolved("certified"))
            round_recs.append({
                "round": r,
                "gen_calls_after": self.gen_calls,
                # ---- 2026-11-10 新增（task-14 验收要求）----
                # 池是否真的被 expand/requery 扩了：单调增长是缺陷 B 修好的直接证据
                "n_candidates_before": n_cand_before,
                "n_candidates_after": len(eng.cands),
                "expand_added_this_round": len(eng.cands) - n_cand_before,
                "requery_added_this_round": eng.requery_added - requery_before,
                "n_retrievals": getattr(world.ledger, "retrievals", 0),
                # --------------------------------------------
                "n_body_read": len(read_this_round),
                "read_keys": [list(k) for k in read_this_round],
                "n_judgments": len(rnd_js),
                "judge_ok": rnd_ok,
                "n_downgraded": len(st.downgraded),
                "unresolved_before": sorted(before_unres),
                "unresolved_after": sorted(after_unres),
                "unresolved_delta": len(before_unres) - len(after_unres),
                "n_actions": len(acts_this_round),
                "actions": [a["action"] for a in acts_this_round],
                "round_stalled": bool(read_this_round) and not acts_this_round,
                "stalled_reason": stalled_reason,
            })

        # ---------- 排序（与单轮臂完全相同） ----------
        ranked = st.rank(list(eng.cands))[:budget]
        self.last_state = st
        self.last_judgments = all_judgments
        self.last_downgraded = list(st.downgraded)
        self.last_retracted = list(st.retracted)
        rep = eng.finish_report()
        rep.update({
            "arm": self.ARM,
            "cand_mode": CAND_MODE,
            "start_record": self.start_record(world, plan, allf),
            "note": spec.note,
            "multi_round": True,
            "rounds": rounds,
            "per_round": per_round,
            "bm25_read": spec.bm25_read,
            "propagate": spec.propagate,
            "round_records": round_recs,
            "gen_calls": self.gen_calls,
            "gen_call_cap": self.call_cap,
            "plan_ok": True,
            "judge_ok": self.last_judge_ok,
            "n_constraints": len(cons),
            "n_anchor_rejected": len(self.last_anchor_rejected or []),
            "n_judgments": len(all_judgments),
            "n_judge_rejected": len(self.last_judge_rejected or []),
            "downgraded": self.last_downgraded,
            "n_downgraded": len(self.last_downgraded),
            "retracted": self.last_retracted,
            "n_retracted_cids": sum(len(x["cids"]) for x in self.last_retracted),
            "state_stats": st.stats(),
            "h1": st.h1_metrics(seed=0),
            "read_keys": [list(k) for k in eng.read_keys],
            "n_body_reads": len(eng.read_keys),
            "n_sig_reads": max(0, world.ledger.funcs_read - len(eng.read_keys)),
            "actions": eng.log,
            "ranked": [list(k) for k in ranked],
        })
        self.last_arm_report = rep
        self.last_actions = eng.log
        return [(k[0], k[1]) for k in ranked]

    def _brief(self, st, cons):
        """把已形成的证据折成**程序统计**的一小段文字，供下一轮提示使用。

        必须是程序产出的计数，不能让模型自己总结——否则「证据摘要」会成为
        注入下一轮判断的不可核验信息，正好绕开本机制的证据闸门。
        """
        unres = st.unresolved("claimed")
        n_sup = sum(len(s.claimed[V_SUPPORT]) for s in st.funcs.values())
        n_cnt = sum(len(s.claimed[V_COUNTER]) for s in st.funcs.values())
        covered = [c for c in st.corder if c not in unres]
        parts = ["已检查 %d 个函数体；累计 responsible 声明 %d 条、"
                 "not_responsible 声明 %d 条。"
                 % (sum(1 for s in st.funcs.values() if s.read), n_sup, n_cnt)]
        parts.append("已有函数被判 responsible 的约束（视为已解决）: %s"
                     % (", ".join(covered) if covered else "(无)"))
        parts.append("还没有任何函数被判 responsible 的约束（仍待查）: %s"
                     % (", ".join(unres) if unres else "(无)"))
        return "\n".join(parts)

    # ---------------------------------------------------------- 主入口
    def run_world(self, world, q_terms, text, budget=10):
        self.world = world
        self._issue_text = text
        self.gen_calls = 0
        self.last_prompt_chars = {"call1": 0, "call2": 0}
        self.last_plan_ok = None
        self.last_judge_ok = None
        self.last_judge_rejected = []
        self.last_downgraded = []
        self.last_retracted = []
        self.last_actions = None
        self.last_state = None
        self.last_constraints = None
        self.last_arm_report = None

        spec = ARMS[self.ARM]
        allf = world.all_functions()
        if not allf:
            self.last_plan_ok = False
            self.last_arm_report = {"arm": self.ARM, "plan_ok": False,
                                    "fallback": "empty_universe",
                                    "gen_calls": 0}
            return []

        files, _seeds, _all = self.build_candidates(world)
        # 第 1 次调用（所有臂共用同一份提示，避免臂间 call-1 漂移）
        plan, idx, rejected = self.split_and_plan(world, text, files)
        if plan is None:
            # 规划失败：显式退回 BM25 序。gen_calls 已记 1，last_plan_ok=False
            # 供 runner 统计失败率——**不得静默**。
            self.last_plan_ok = False
            self.last_arm_report = {
                "arm": self.ARM, "plan_ok": False, "gen_calls": self.gen_calls,
                "gen_call_cap": GEN_CALL_CAP, "fallback": "bm25_order",
                "n_anchor_rejected": len(rejected or []),
                "plan_rejected": (rejected or [])[:12],
            }
            return [(f["path"], f["qname"]) for f in allf[:budget]]

        self.last_plan_ok = True
        self.last_plan = plan
        if spec.rerank:
            return self._run_a1(world, text, budget, allf)
        # **budget 必须真正生效**：早期 _run_ladder 内部用 spec.read_budget，
        # 外部传入的 budget 只在 fallback 分支用到。于是 K=8 / K=15 三臂
        # 读数完全相同（都是 6）——那不是「加预算无用」，是参数没生效。
        # 这里用一次性的 spec 副本覆盖 read_budget，不改全局 ARMS 表
        # （ARMS 是预注册表，不得被运行期改写）。
        if spec.rounds > 1:
            return self._run_rounds(world, q_terms, text, budget, plan)
        return self._run_ladder(world, q_terms, text, budget, plan)

    # ---------------------------------------------------------- 动作流水落盘
    def dump_actions_jsonl(self, path, iid, arm=None):
        """把本次 run 的动作流水落成一行 jsonl，与 run 一一对应。

        每行含：iid、arm、seq、phase、action、触发依据的 cid、当时的 value 与
        value 分解、以及动作细节（选中的函数、来自哪条扩路等）。动作日志本身就是
        事后复核的原始材料，不从任何派生量重算。
        """
        rep = self.last_arm_report or {}
        row = {
            "iid": iid,
            "arm": arm or self.ARM,
            "gen_calls": rep.get("gen_calls", self.gen_calls),
            "gen_call_cap": GEN_CALL_CAP,
            "plan_ok": rep.get("plan_ok"),
            "judge_ok": rep.get("judge_ok"),
            "action_counts": rep.get("action_counts"),
            "read_keys": rep.get("read_keys"),
            "n_downgraded": rep.get("n_downgraded"),
            "downgraded": rep.get("downgraded"),
            "retracted": rep.get("retracted"),
            "state_stats": rep.get("state_stats"),
            "actions": rep.get("actions"),
            "ranked": rep.get("ranked"),
        }
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return p


BODY_OPEN = chr(96) * 3 + "python"
BODY_CLOSE = chr(96) * 3


# ---------------------------------------------------------------- 五个臂
# 注册 id 是 M8A1 / M8A2 / M8A3 / M8A3r / M8A4；臂名（报告里用的）是 A1..A4。
@register
class M8A1(M8Mechanism):
    ARM = "A1"


@register
class M8A2(M8Mechanism):
    ARM = "A2"


@register
class M8A3(M8Mechanism):
    ARM = "A3"


@register
class M8A3r(M8Mechanism):
    ARM = "A3r"


@register
class M8A4(M8Mechanism):
    ARM = "A4"


# ---------------------------------------------------------------- 多轮臂
# 与 A1–A4 **共用同一个状态层与同一份代码**，只差 ArmSpec 里那几个字段。
# 单独计费：cap = 1 + rounds（R3=4，R6=7），不与主臂混算（协议 §2.4）。
@register
class M8R3(M8Mechanism):
    ARM = "R3"


@register
class M8R3s(M8Mechanism):
    ARM = "R3s"


@register
class M8R3p(M8Mechanism):
    ARM = "R3p"


@register
class M8R3pd(M8Mechanism):
    ARM = "R3pd"


@register
class M8R5(M8Mechanism):
    """R3 + 修好的 expand 触发 + by_requery。5 次调用（1 拆分 + 4 轮）。"""
    ARM = "R5"


@register
class M8R5s(M8Mechanism):
    """R5 的 BM25 选读对照：读谁不看状态。R5 − R5s = 证据驱动搜索的净价值。"""
    ARM = "R5s"


ARM_CLASSES = {"A1": M8A1, "A2": M8A2, "A3": M8A3,
               "A3r": M8A3r, "A4": M8A4,
               "R3": M8R3, "R3s": M8R3s, "R3p": M8R3p,
               "R5": M8R5, "R5s": M8R5s,
               "R3pd": M8R3pd}


def get_arm(arm):
    """按臂名取类：get_arm("A4") -> M8A4。给 ladder runner 用。

    A0 **不在本文件**：它由 ladder runner 用 BM25 序构造（不调模型、不读源码）。
    这里显式报错而不是静默返回某个臂——A0 被误当成"某个 M8 臂"会让整条梯子的
    差值失去含义。
    """
    if arm == "A0":
        raise KeyError("A0 不由 m8_constraint_adaptive 实现；"
                       "请由 ladder runner 用 BM25 序构造")
    if arm not in ARM_CLASSES:
        raise KeyError("未知臂 %r，可选 %s" % (arm, sorted(ARM_CLASSES)))
    return ARM_CLASSES[arm]
