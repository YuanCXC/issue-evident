"""M8 的程序化状态层：约束表、证据状态、value 函数、五动作判据。

零模型调用、零 gold。这一层是 M8 的**全部决策**：模型只提供两样输入
  (1) 约束拆分 + 规划（第 1 次调用）
  (2) 批量判断 + 逐字 evidence（第 2 次调用）
之后的一切都在本模块里以确定性的纯程序完成，禁止任何概率或模型参与。

预注册权重（**禁止在 Lite 300 上调**；改动即作废本轮读数）
--------------------------------------------------------
    value(f) = 1.0 * |verified_support(f)|
             + 0.5 * |unresolved 交 linked(f)|
             - 1.0 * |verified_counter(f)|
             + 0.1 * s0norm(f)
    s0norm(f) = 1 / (1 + ln(1 + s0_rank(f)))

  1.0   一条已核验支持 = 一个完整证据单位。
  0.5   一条未决但有关联的约束 = 半个单位。它只表示「这里还可能有关」，尚未被源码
        确认。取半而不是 1：若取 1，机制会退化成「按锚点词面排序」，与 A1 无差别，
        于是 A2 以上整条梯子失去意义。
 -1.0   一条已核验反证抵掉一条已核验支持（对称）。不对称会让 counter 变成无害项，
        而 §17.27.3 实测 counter 有 17% 指向真 gold，把它当无害项会放大该错误。
  0.1   s0_rank 只做同分兜底。s0norm 属于 (0, 1]，故该分量上界 0.1，**不可能**压过
        一条额外支持（+1.0），也**不可能**抵掉一条反证（-1.0）。

最终排序（top-10，全部程序化）
    主键 |verified_support| 降序 → 次键 |verified_counter| 升序（即 -|counter| 降序）
    → 再次 |unresolved 交 linked| 降序 → 最后 s0_rank 升序。
    只用 **certified** 层：被证据闸门降级、被 Rule W 撤销的判断一律不进最终排序。

证据闸门（§17.27 的直接对策）
----------------------------
§17.27.3 实测：70 条判断里只有 3 条能逐字核验（77% 无依据，counter 17% 指向真 gold）。
故 support / counter 必须给出**在所读函数体中逐字出现**的 evidence（去空白后子串比对），
不通过即降级为 unknown 并单独计数（downgraded）。没有这道闸，状态更新就是在拿
模型的幻觉当证据用。

两个「声明层 vs 认证层」
----------------------
    声明层 claimed     模型说什么就装什么，不过闸。用于**动作决策**。
    认证层 certified   过闸 + Rule W 撤销后。用于**最终排序**。

为什么决策层不过闸（这是有意的，不是取巧）
  证据只到达一次（第 2 次调用），此后只有撤销、没有新增。若先在决策时就把
  降级判断剔除，则「暂停 → 撤销 → 恢复」这条链在结构上不可能发生，
  resume 会永远为 0，也就无法验证它是否存在。故决策层用声明层，结算层用认证层，
  并统计 pause_on_retracted（乐观暂停里有多少在结算时被撤销）。
  被撤销的支持**绝不进入最终排序**——降级判断不会污染输出。

五动作判据（写死，可逐条复核）
------------------------------
  continue  当前分支（= 当前函数所在文件）内仍有**未读**候选 g，且
            linked(g) 交 unresolved 非空。next = 其中 value 最高者（平局取 s0_rank 小）。
  pause(f)  f 已读；linked(f) 非空；linked(f) 中**每条** cid 都有 f 之外的函数
            support；且 f 无 verified counter。pause_reason = linked(f)。
  switch    存在未读、未暂停候选 g，使 value(g) > value(current) + 1e-9。
  resume    某被暂停分支的 pause_reason 里至少一条 cid **重新变成 unresolved**
            （因为支持它的函数被 verified_counter 推翻 = Rule W，或该支持本身
            来自被降级判断 = 证据闸门）→ 恢复该分支。
  expand    unresolved 中存在**没有任何候选 linked 到它**的 cid → 三路扩：
            (a) by_file 该 cid 提到的文件；(b) by_name(anchor)；(c) 该类内兄弟。
            **禁止全仓重算 BM25**（那会把「扩」变成第二次检索，等于绕过 2 次预算）。

Rule W（witness integrity，预注册）
----------------------------------
  一个函数若带有任何 verified counter，判为「已被反驳为缺陷点」，其 verified support
  **不作为覆盖证据**（撤销）。理由：一个已被源码明确反驳的位置不能同时充当
  「该约束在别处已满足」的证人。
  撤销在**结算时**统一做，而不是逐个判断时做，使认证层与判断的折叠顺序无关
  （顺序无关是可复核性的前提）。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 预注册常量
W_SUPPORT = 1.0
W_UNRESOLVED_LINKED = 0.5
W_COUNTER = -1.0
W_S0 = 0.1
VALUE_EPS = 1e-9

# ---------------------------------------------------------------- 判断语义（v2）
# 2026-11-09 运行前修订（Lead 裁定，协议 §2.2bis）：**换的是状态键定义，不是创新**。
#
# 旧定义把两件不同的事压成了一个 verdict：
#   适用性 applicability  这段代码与 c_i 相关 —— 很多函数都成立
#   责任性 responsibility 这个函数就是必须被改的那个 —— 极少成立，这才是定位目标
# 压平的后果：「约束在这里适用」被当成「约束已解决」，于是**找到第一个适用位置
# 就停止搜索**。unresolved(ci) ⇔ cov(ci)=∅，而 cov 只认 support，故模型给出
# 一条 support 就立刻让该约束退休，所有关联它的未读候选全部从 continue 池消失。
# 实测：566 个候选里 unread 且 linked 到 unresolved 的数量 = 0 —— 那正是退休机制的
# 读数，不是「候选不够」。即便约束再多、锚点再宽，第一条 support 也会让它退休。
#
# 新定义：
#   responsible      源码行为与 expected **不符** → 这里就是要改的位置（rare）
#   not_responsible  源码行为与 expected **一致** → 这里不用改（只做排除，不退休）
#   unknown          仅凭这段源码无法判断
#
# 状态：resolved(ci) ⇔ responsible(ci) ≠ ∅；not_responsible 只做排除。
#
# 为什么这样修就够：responsible 是**稀有且具体**的信号，普通「适用」不再退休约束。
# 是否真的够，由停滞率探针的四条门槛（尤其「unresolved 非空的轮次占比 ≥ 60%」）
# 用数字回答，而不是靠这段推理。
V_RESPONSIBLE = "responsible"
V_NOT_RESPONSIBLE = "not_responsible"
V_UNKNOWN = "unknown"
VERDICTS = (V_RESPONSIBLE, V_NOT_RESPONSIBLE, V_UNKNOWN)

# 内部沿用旧名，避免大面积改动引入风险；值已是新语义。
# 任何读到 V_SUPPORT/V_COUNTER 的代码，拿到的都是新语义的字符串。
V_SUPPORT = V_RESPONSIBLE
V_COUNTER = V_NOT_RESPONSIBLE

# 兼容旧拼写：旧 trace / 旧桩若回放 support/counter，按新语义解释。
LEGACY_ALIAS = {
    "support": V_RESPONSIBLE,
    "counter": V_NOT_RESPONSIBLE,
    V_RESPONSIBLE: V_RESPONSIBLE,
    V_NOT_RESPONSIBLE: V_NOT_RESPONSIBLE,
    V_UNKNOWN: V_UNKNOWN,
}

ST_UNCHECKED = "unchecked"
ST_QUEUED = "queued"
ST_INSPECTED = "inspected"
ST_PAUSED = "paused"
ST_RESUMED = "resumed"

ACT_CONTINUE = "continue"
ACT_PAUSE = "pause"
ACT_SWITCH = "switch"
ACT_RESUME = "resume"
ACT_EXPAND = "expand"
ACTIONS = (ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH, ACT_RESUME, ACT_EXPAND)

TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SUBWORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+")
PY_PATH_RE = re.compile(r"[A-Za-z0-9_./\-]+\.py")


def tokens(s):
    """标识符 → 子词。snake_case 与 CamelCase 都拆开。

    为什么必须拆：issue 里写的是 max_span，函数名里是 span_limit，
    按整标识符比对会得到「零重合」，于是 A3r 的相关性恒为 0、动作永不触发。
    这不是阈值问题，是词表口径问题，必须在词表这一层解决。
    """
    out = []
    for m in TOKEN_RE.finditer(s or ""):
        for sub in SUBWORD_RE.findall(m.group(0)):
            sub = sub.lower()
            if sub:
                out.append(sub)
    return out


def norm_ws(s):
    """去空白归一。证据比对与文档口径一致：只比字符序列，不比行结构。"""
    return " ".join((s or "").split())


def s0norm(rank):
    """s0_rank 映射到 (0, 1]。名次越好值越大，但上界 1 且乘 0.1 后不超过 0.1。"""
    r = max(1, int(rank or 10 ** 9))
    return 1.0 / (1.0 + math.log(1.0 + r))


def value_from_counts(n_support, n_unresolved_linked, n_counter, s0_rank):
    """预注册 value 函数。参数是计数不是集合，便于逐条复核。"""
    return (W_SUPPORT * n_support
            + W_UNRESOLVED_LINKED * n_unresolved_linked
            + W_COUNTER * n_counter
            + W_S0 * s0norm(s0_rank))


def gate(verdict, evidence, body):
    """证据闸门。返回 (kept_verdict, reason)。

    规则：verdict 属于 {responsible, not_responsible} 时，evidence 必须是 body 中
    **逐字出现**的子串（双方都去空白后比较）。不通过一律降级为 unknown，
    并让调用方计数。unknown 本来就不要求证据，原样保留（reason=unknown_ok）。

    **闸门只管引用真实性，不管判断正确性**（这是已知边界，必须写在报告里）：
    模型从函数体里随便复制一行 return min(...) 也能过闸。它保证 evidence 不是
    编造的，不保证该 verdict 是对的。故 H1 必须配打乱配对证伪（见 h1_shuffle_test）。

    为什么必须去空白：模型摘录源码时常改缩进/换行。只比字符序列既够严格
    （改一个字符就抓得住），又不会因为缩进差异造成系统性误杀。

    **大小写敏感**：body 必须是**原始函数体**，不能是小写归一体。
    早先传小写 body 时，if value is None: 这类含大写的逐字证据会被判为
    「不逐字」而系统性误降级——那道闸就不是在查编造，而是在查大小写。
    linked 用的 body_norm 是另一份数据，两者不得混用。
    """
    # 旧拼写 support/counter 一律按新语义解释（回放旧 trace / 旧桩时用）
    verdict = LEGACY_ALIAS.get(verdict, verdict)
    if verdict not in VERDICTS:
        return V_UNKNOWN, "bad_verdict"
    if verdict == V_UNKNOWN:
        return V_UNKNOWN, "unknown_ok"
    ev = norm_ws(evidence)
    nb = norm_ws(body)
    if not ev:
        return V_UNKNOWN, "empty_evidence"
    if not nb:
        return V_UNKNOWN, "no_body"
    if ev in nb:
        return verdict, "verbatim"
    return V_UNKNOWN, "not_verbatim"


# ---------------------------------------------------------------- 关联扩展（S1d）
# 2026-11-09 运行前修订（Lead 裁定）。实测 M2 = 未读候选 linked 到任一 cid 仅
# 0.11%（我独立复算 4 题 / 1841 个未读候选），8/12 题「未读且 linked 到 unresolved」
# 为 0。对未读候选 value = 0.5 * |unresolved 交 linked| + 0.1 * s0norm，前者恒为 0 时
# value 严格单调于 s0norm，故 argmax 恒等于 BM25 头名。这是恒等后果，不是经验发现，
# 所以加轮数 / 换模型都不会改变它。
#
# 根因：auto_link 对未读函数只能用 qname/path 做锚点匹配，锚点必须出现在函数名里
# 才连得上。用户方案第 3 步「构建约束—候选—检查分支关联」只做了一路。本模块把它
# 扩成三路并集，且强 / 弱分开记账。

LINK_MODE_NAME_ONLY = "name_only"
LINK_MODE_THREE_WAY = "three_way"
LINK_MODE_STRUCT_ONLY = "struct_only"
LINK_MODE_LEX_ONLY = "lex_only"
LINK_MODES = (LINK_MODE_NAME_ONLY, LINK_MODE_THREE_WAY,
              LINK_MODE_STRUCT_ONLY, LINK_MODE_LEX_ONLY)
"""struct_only / lex_only 是**诊断模式，不是实验臂**。

存在理由：三路全开时 M1=100%，但 W4 显示词面路在 2/3 题与 BM25 序 Spearman>=0.95。
若不拆开，无法判断 M1 是「关联扩展真的带来转向」还是「一个近似 BM25 的噪声项在
扰动 argmax」。这两个模式只用于归因，产物里必须标注 diag=True。"""

LINK_SRC_NAME = "name"
LINK_SRC_STRUCT = "struct"
LINK_SRC_LEX = "lex"

W_LINK_STRONG = 0.5
"""强关联（名字命中）在 value 里的系数。等于预注册的 W_UNRESOLVED_LINKED，
不新增语义——名字路的权重就是既有那条，于是 name_only 模式与旧实现逐位相等（W5）。"""

W_LINK_WEAK = 0.25
"""弱关联（结构 / 词面）的系数。预注册 0.25 < 0.5。理由：若弱关联也取 0.5，
等于把锚点铺满全仓，value 就退化成「谁被关联得多谁靠前」，与「哪个函数真的要改」
无关。这是新常量，不动 W_*，且可一键关闭（link_mode=name_only）。"""

N_STRUCT = 8
"""每条约束经结构路最多扩几个候选（按 s0_rank 取最近）。预注册，不在 Lite 300 上调。"""

LEX_MIN_SHARED = 2
"""词面路要求约束标识符与候选词元至少共享几个子词。预注册。
取 2 而非 1：1 个子词的命中（如 span）几乎每个函数都有，会把弱关联铺满。"""

LEX_COMMON = frozenset(
    "return if else self def class for in not and or is none true false import "
    "from the a an to of value values args kwargs result data type name path".split()
)
"""词面路要排除的通用标识符。否则任何一行源码都会命中。"""

# ---------------------------------------------------------------- expand 修复
# 2026-11-10 Lead 实测缺陷 A：旧判据「cid 没有任何候选 linked 到它」在 6/6 题上恒假，
# 每个 cid 都有 16–20 个 linked 候选，expand 从开始就永久失效
# （这正是 H2-a「五动作只触发 3 类」的直接原因）。
EXPAND_TRIGGER_NEVER_LINKED = "never_linked"
EXPAND_TRIGGER_NO_UNREAD_LINKED = "no_unread_linked"
EXPAND_TRIGGER = EXPAND_TRIGGER_NO_UNREAD_LINKED
"""expand 触发判据。可切换以便消融：

  never_linked       cid 没有任何候选 linked 到它（旧，实测恒假）
  no_unread_linked   cid 没有**未读**候选 linked 到它（新，实测 6/6 成立）

新判据的语义更对：还有未读候选挂着某 cid -> 该 continue 去读；
都读完了还没解决 -> 才该 expand 去扩。这是「可恢复剪枝」的镜像。"""

# ---------------------------------------------------------------- requery 路由
# 缺陷 B：expand 原有三路（by_file / by_name / sibling）都只从**已存在的关系**取，
# 候选池在 call1 之前就定死，证据再多也不会改变它。
# by_requery 是第 4 路：用 unresolved cid 的 anchors+expected 重拼 query，
# 复用 pool 的 BM25 对**全仓**重打分，把池外函数并入候选。
# **零模型调用**，只消耗 world.ledger 的 retrievals。
REQUERY_ENABLED = True
REQUERY_TOP_N = 8
REQUERY_MIN_TOKEN_LEN = 3

# ---------------------------------------------------------------- H1 判别力检验
def relevance_of(evidence, constraint):
    """evidence 与某条约束的**可复核**相关性。0.0 表示不相关。

    这是 H1 的第二指标（verbatim_and_relevant）的判据，必须纯程序、可复核。
    判据（写死，两条任一成立即算相关）:
      R1 词面：evidence 里出现的标识符，与约束的 anchors / trigger / actual /
         expected 的**标识符集合**有交集（子词口径，与 tokens() 一致）。
      R2 结构：evidence 里出现的标识符，其子词命中约束 anchors 的子词。
    两者都要求**命中至少一个与约束有关的名词**，只靠通用词（return/if/self）
    不算相关——否则任何一行源码都会通过，第二指标就失去判别力。
    """
    if not evidence or constraint is None:
        return 0.0
    common = {"return", "if", "else", "self", "def", "class", "for", "in",
              "not", "and", "or", "is", "none", "true", "false", "import",
              "from", "the", "a", "an", "to", "of"}
    ev = set(tokens(evidence)) - common
    if not ev:
        return 0.0
    anchor_t = set()
    for a in (constraint.anchors or []):
        anchor_t |= set(tokens(str(a)))
    anchor_t -= common
    if not anchor_t:
        return 0.0
    # R1/R2：evidence 的标识符子词是否命中锚点子词
    hit = ev & anchor_t
    return len(hit) / max(1, len(anchor_t))


def h1_shuffle_test(claims, seed=0):
    """H1 的**证伪**检验：把 cid 与 evidence 随机错配，重跑相关性判据。

    为什么这是本轮最有价值的检验：它不需要任何模型。如果「打乱配对」后的
    verbatim_and_relevant_rate 与真配对相差很小，说明该判据测不出
    「evidence 是否真的支撑这条约束」，H1 直接作废。

    返回 {real, shuffled, gap, n}。判据：gap < 10pp 即 H1 作废。
    """
    import random as _r
    real_num = real_den = 0
    sh_num = sh_den = 0
    rng = _r.Random(seed)
    for cl in claims:
        c = cl.get("constraint")
        ev = cl.get("evidence") or ""
        verdict = cl.get("verdict")
        kept = cl.get("kept")
        if verdict not in (V_SUPPORT, V_COUNTER) or not kept:
            continue
        real_den += 1
        if relevance_of(ev, c) > 0:
            real_num += 1
    # 打乱：在同题的 evidence 池里随机错配 cid
    pool = [(cl.get("evidence") or "", cl.get("constraint"))
            for cl in claims
            if cl.get("verdict") in (V_SUPPORT, V_COUNTER) and cl.get("kept")]
    evs = [e for e, _ in pool]
    cs = [c for _, c in pool]
    rng.shuffle(cs)
    for ev, c in zip(evs, cs):
        sh_den += 1
        if relevance_of(ev, c) > 0:
            sh_num += 1
    real = (real_num / real_den) if real_den else 0.0
    sh = (sh_num / sh_den) if sh_den else 0.0
    return {"real_rate": real, "shuffled_rate": sh, "gap": real - sh,
            "n": real_den}


# ---------------------------------------------------------------- 约束
@dataclass
class Constraint:
    """第 1 次调用产出的一条约束。

    trigger     触发这个约束的条件（什么情况下该约束适用）
    actual      修复前代码在做什么
    expected    修复后应该做什么
    anchors     从 issue 原文抽出的标识符（用于关联候选：名字/路径/源码词面）
    source_span issue 中被引用的原始片段
    """
    cid: str
    trigger: str = ""
    actual: str = ""
    expected: str = ""
    anchors: list = field(default_factory=list)
    source_span: str = ""

    @property
    def text(self):
        return " ".join([self.trigger, self.actual, self.expected,
                         self.source_span] + [str(a) for a in self.anchors])


# ---------------------------------------------------------------- 单函数状态
@dataclass
class FuncState:
    path: str
    qname: str
    s0_rank: int = 10 ** 9
    status: str = ST_UNCHECKED
    # S1d：强 / 弱关联分开记账，每个 cid 都能追溯到具体路（W1 可审计）
    linked_strong: set = field(default_factory=set)   # 名字命中（强）
    linked_weak: dict = field(default_factory=dict)   # cid -> link_src(struct/lex)
    link_src: dict = field(default_factory=dict)      # cid -> 命中的路列表
    claims: list = field(default_factory=list)        # 模型的原始声明（未过闸）
    claimed: dict = field(default_factory=lambda: {V_SUPPORT: set(), V_COUNTER: set(),
                                                   V_UNKNOWN: set()})
    verified: dict = field(default_factory=lambda: {V_SUPPORT: set(), V_COUNTER: set(),
                                                    V_UNKNOWN: set()})
    retracted: dict = field(default_factory=lambda: {V_SUPPORT: set(), V_COUNTER: set()})
    read: bool = False
    judged: bool = False
    pause_reason: set = field(default_factory=set)
    body_raw: str = ""     # 原文，供证据闸门逐字核验（**大小写敏感**）
    body_norm: str = ""    # 小写归一，供约束关联（linked）使用

    @property
    def key(self):
        return (self.path, self.qname)

    @property
    def linked(self):
        """强并弱。**只读**：写关联一律走 add_link，保证集合与来源表永远一致。"""
        return set(self.linked_strong) | set(self.linked_weak)

    def add_link(self, cid, src):
        """登记一条关联并记来源。强路命中时把弱条目清掉（强优先）。"""
        lst = self.link_src.setdefault(cid, [])
        if src not in lst:
            lst.append(src)
        if src == LINK_SRC_NAME:
            self.linked_strong.add(cid)
            self.linked_weak.pop(cid, None)
        elif cid not in self.linked_strong:
            self.linked_weak[cid] = src

    def verified_counter_cids(self):
        return set(self.verified[V_COUNTER])

    def verified_support_cids(self):
        return set(self.verified[V_SUPPORT])


# ---------------------------------------------------------------- 状态机
class M8State:
    """约束—假设—证据状态。纯数据 + 纯规则。"""

    def __init__(self, constraints, rule_w=False,
                 link_mode=LINK_MODE_NAME_ONLY):
        # Rule W 在新语义下默认关闭，理由见 certify()。开关保留以便审计。
        self.rule_w = bool(rule_w)
        if link_mode not in LINK_MODES:
            raise ValueError("未知 link_mode %r，可选 %s" % (link_mode, LINK_MODES))
        self.link_mode = link_mode
        # 结构路是否还有扩展余量（每 cid 上限 N_STRUCT 由 _struct_quota 管）
        self._struct_pending = link_mode in (LINK_MODE_THREE_WAY,
                                             LINK_MODE_STRUCT_ONLY)
        self._struct_quota = {}     # cid -> 已扩出的数量（预注册上限 N_STRUCT）
        self.cons = {}
        self.corder = []
        for c in constraints:
            if not c.cid or c.cid in self.cons:
                continue
            self.cons[c.cid] = c
            self.corder.append(c.cid)
        self.funcs = {}
        self.downgraded = []     # 闸门降级的判断
        self.retracted = []      # Rule W 撤销的支持
        self.certified = False

    # ---------- 登记 ----------
    def fu(self, f):
        """按 (path, qname) 取/建 FuncState。f 是 world 的函数字典。"""
        key = (f["path"], f["qname"])
        st = self.funcs.get(key)
        if st is None:
            st = FuncState(path=f["path"], qname=f["qname"],
                           s0_rank=int(f.get("s0_rank") or 10 ** 9))
            self.funcs[key] = st
        return st

    def auto_link(self, f, body=None):
        """按**三路并集**把函数关联到约束（S1d）。这是 linked 的唯一来源。

        link_mode=name_only（默认关闭扩展）：只走名字路，**与旧实现逐位相等**（W5）。
        link_mode=three_way：三路并集，强 / 弱分开记账。

        三路定义（全部写死、可复核）:
          名字 name    锚点出现在 qname/path；或（已读时）出现在函数体中。
                       命中即**强关联**，权重 W_LINK_STRONG=0.5（= 既有预注册权重）。
          结构 struct  若存在同文件、已 linked 到 c_i 的函数 g，则 f 继承 c_i 的
                       弱关联，link_src="struct"。每 c_i 最多 N_STRUCT=8 个，
                       按 s0_rank 取最近的。这是用户方案第 ③ 步「候选—约束关联」
                       的近似：关系信息只能走同文件 / 同类包含（库无调用边）。
          词面 lex     c_i 的 expected/trigger/actual 的标识符子词，与候选的
                       qname/path 子词（已读时并入 body 子词）至少共享
                       LEX_MIN_SHARED=2 个非通用子词 → 弱关联，link_src="lex"。

        为什么结构路必须由"已 linked"出发：否则它只能从锚点出发，而锚点本来就是
        名字路，两路会退化成同一路。这里以"当前已被关联的候选"为种子向外扩一层。
        """
        st = self.fu(f)
        q = (f.get("qname") or "").lower()
        p = (f.get("path") or "").lower()
        bn = st.body_norm if body is None else norm_ws(body).lower()
        newly = set()

        # ---------------- 路 1：名字（强） ----------------
        for cid in self.corder:
            c = self.cons[cid]
            if self._name_hit(c, q, p, bn):
                if cid not in st.linked_strong:
                    st.add_link(cid, LINK_SRC_NAME)
                    newly.add(cid)

        if self.link_mode == LINK_MODE_NAME_ONLY:
            return newly

        # ---------------- 路 2：结构（弱） ----------------
        # 种子 = 同文件里**已经**被强关联到 c_i 的函数（不含自己）
        if self.link_mode in (LINK_MODE_THREE_WAY, LINK_MODE_STRUCT_ONLY):
            by_file = {}
            for k, s2 in self.funcs.items():
                if k == st.key or not s2.linked_strong:
                    continue
                by_file.setdefault(s2.path, []).append(s2)
            seeds = by_file.get(st.path, [])
            for cid in self.corder:
                if cid in st.linked_strong or cid in st.linked_weak:
                    continue
                if self._struct_quota.get(cid, 0) >= N_STRUCT:
                    continue          # 预注册上限：每 cid 最多扩 N_STRUCT 个
                hit = any(cid in s2.linked_strong for s2 in seeds)
                if hit:
                    st.add_link(cid, LINK_SRC_STRUCT)
                    self._struct_quota[cid] = self._struct_quota.get(cid, 0) + 1
                    newly.add(cid)

        # ---------------- 路 3：词面（弱） ----------------
        if self.link_mode not in (LINK_MODE_THREE_WAY, LINK_MODE_LEX_ONLY):
            return newly
        cand_tok = set(tokens(q)) | set(tokens(p))
        if bn:
            cand_tok |= set(tokens(bn))
        cand_tok -= LEX_COMMON
        if cand_tok:
            for cid in self.corder:
                if cid in st.linked_strong or cid in st.linked_weak:
                    continue
                c = self.cons[cid]
                ctok = set()
                for part in (c.expected, c.trigger, c.actual):
                    ctok |= set(tokens(part))
                ctok -= LEX_COMMON
                if len(ctok & cand_tok) >= LEX_MIN_SHARED:
                    st.add_link(cid, LINK_SRC_LEX)
                    newly.add(cid)
        return newly

    @staticmethod
    def _name_hit(c, q, p, bn):
        """名字路的判据（与旧实现逐字节相同，W5 依赖这一点）。"""
        for a in c.anchors:
            al = str(a).strip().lower()
            if not al:
                continue
            if q == al or q.endswith("." + al) or q.endswith("_" + al):
                return True
            if al in q or al in p:
                return True
            if bn and al in bn:
                return True
        return False

    def link(self, key, cid, src=LINK_SRC_NAME):
        """显式登记一条关联（expand 等动作使用）。默认按强关联记。"""
        if key in self.funcs and cid in self.cons:
            self.funcs[key].add_link(cid, src)

    # ---------- 证据安装（声明层） ----------
    def install(self, f, cid, verdict, evidence, body):
        """装一条**声明**判断（不过闸）。返回是否被接受。"""
        if cid not in self.cons:
            return False
        st = self.fu(f)
        st.claims.append({"cid": cid, "verdict": verdict,
                          "evidence": evidence or "", "body": body or ""})
        st.judged = True
        if verdict in VERDICTS:
            st.claimed[verdict].add(cid)
        # 模型判过某条约束 => 该函数与这条约束确有关联。按**强**关联记：
        # 有判断比锚点匹配更可信，故覆盖弱关联（add_link 内部强优先）。
        st.add_link(cid, LINK_SRC_NAME)
        return True

    # ---------- 结算（认证层） ----------
    def certify(self):
        """过闸 + Rule W。可重复调用，幂等（每次都从 claims 重算）。"""
        self.downgraded = []
        self.retracted = []
        for key, st in self.funcs.items():
            st.verified = {V_SUPPORT: set(), V_COUNTER: set(), V_UNKNOWN: set()}
            st.retracted = {V_SUPPORT: set(), V_COUNTER: set()}
            for cl in st.claims:
                kept, reason = gate(cl["verdict"], cl["evidence"], cl["body"])
                if kept != cl["verdict"]:
                    self.downgraded.append({
                        "path": st.path, "qname": st.qname, "cid": cl["cid"],
                        "from": cl["verdict"], "to": kept, "reason": reason,
                        "evidence": (cl["evidence"] or "")[:160],
                    })
                st.verified[kept].add(cl["cid"])
        # ---------- Rule W：在新语义下**已停用**（默认 rule_w=False） ----------
        # 旧语义：counter = 「源码明确反驳该假设在此处成立」，所以一个带 counter 的
        #   函数不能同时充当「该约束在别处已满足」的证人 → 撤销它的 support。
        # 新语义：not_responsible(C1) = 「C1 在这里已满足」（不退休约束），
        #   responsible(C2) = 「C2 在这里被违反」。**这是关于两条不同约束的独立事实**，
        #   一条成立不削弱另一条。旧 Rule W 会把一个函数对 C2 的责任性一并撤销，
        #   恰好丢掉真正的定位目标——那是把错误放大，不是修正。
        # 故默认关闭；保留开关仅为可审计地展示「旧规则在新语义下失效」。
        # 后果：resume 少了一个触发源（Rule W 撤销），只剩证据闸门降级一条。已如实记录。
        if self.rule_w:
            for key, st in self.funcs.items():
                refuted = st.verified[V_COUNTER]
                if not refuted:
                    continue
                moved = set(st.verified[V_SUPPORT])
                if not moved:
                    continue
                st.verified[V_SUPPORT] -= moved
                st.verified[V_UNKNOWN] |= moved
                st.retracted[V_SUPPORT] = moved
                self.retracted.append({
                    "path": st.path, "qname": st.qname,
                    "cids": sorted(moved),
                    "reason": "witness_refuted_by_verified_counter",
                    "counter_cids": sorted(refuted),
                })
        self.certified = True
        return self.downgraded, self.retracted

    # ---------- 集合运算 ----------
    def supports(self, layer="certified"):
        if layer == "claimed":
            return {k: set(st.claimed[V_SUPPORT]) for k, st in self.funcs.items()}
        return {k: set(st.verified[V_SUPPORT]) for k, st in self.funcs.items()}

    def cov(self, cid, layer="certified", exclude=None):
        """cov(ci) = 判断 ci **responsible**（源码行为与 expected 不符）的函数集合。

        注意：not_responsible 不进 cov。它只做排除（该处不用改），**不退休约束**。
        这是 v2 语义的核心：先把「适用范围」与「唯一负责处」分开。
        """
        out = set()
        for k, st in self.funcs.items():
            if exclude is not None and k == exclude:
                continue
            src = st.claimed if layer == "claimed" else st.verified
            if cid in src[V_SUPPORT]:
                out.add(k)
        return out

    def unresolved(self, layer="certified"):
        """unresolved(ci) ⇔ **没有任何函数被判 responsible**。

        v2 前后这个函数的**形状没变**，变的是 cov 的输入语义：
          旧：任一函数 support 即 resolved → 找到第一个「适用」位置就停止搜索
          新：必须有人被判 responsible 才 resolved，not_responsible 不退休
        故新语义下 unresolved 会持续非空，直到找到真正要改的位置——
        这正是「证据累积持续改变搜索范围」的前提。由探针门槛
        「unresolved 非空的轮次占比 ≥ 60%」检验。
        """
        out = []
        for cid in self.corder:
            if not self.cov(cid, layer=layer):
                out.append(cid)
        return out

    def value_terms(self, key, layer="claimed"):
        st = self.funcs[key]
        src = st.claimed if layer == "claimed" else st.verified
        n_sup = len(src[V_SUPPORT])
        n_cnt = len(src[V_COUNTER])
        # S1d：强 / 弱分开计入，**W_* 预注册权重一个都没改**。
        #   strong（名字命中）权重 = W_UNRESOLVED_LINKED（0.5，既有那条）
        #   weak（结构 / 词面）权重 = W_LINK_WEAK（0.25，新常量，可一键关闭）
        # 保留 unresolved_linked 为"强+弱"的未加权计数，供报告与旧断言兼容。
        unres = set(self.unresolved(layer))
        s_unl = len(st.linked_strong & unres)
        w_unl = len(set(st.linked_weak) & unres)
        return {"support": n_sup, "counter": n_cnt,
                "unresolved_linked": s_unl + w_unl,
                "unresolved_linked_strong": s_unl,
                "unresolved_linked_weak": w_unl,
                "s0norm": round(s0norm(st.s0_rank), 6)}

    def value(self, key, layer="claimed"):
        """预注册 value(f)，S1d 把 linked 拆成强 / 弱两项，权重不同。

        value = W_SUPPORT*|responsible| + W_UNRESOLVED_LINKED*strong
              + W_LINK_WEAK*weak - |not_responsible| + W_S0*s0norm

        link_mode=name_only 时 weak 恒为 0，故与旧实现**逐位相等**（W5）。
        """
        t = self.value_terms(key, layer=layer)
        st = self.funcs[key]
        return (W_SUPPORT * t["support"]
                + W_UNRESOLVED_LINKED * t["unresolved_linked_strong"]
                + W_LINK_WEAK * t["unresolved_linked_weak"]
                + W_COUNTER * t["counter"]
                + W_S0 * s0norm(st.s0_rank))

    def rank_key(self, key):
        """最终排序键。主键 support 降序，次键 counter 升序，再次 unresolved 交 linked 降序。"""
        st = self.funcs[key]
        terms = self.value_terms(key, layer="certified")
        return (-terms["support"], terms["counter"],
                -terms["unresolved_linked"], st.s0_rank, st.path, st.qname)

    def rank(self, keys):
        return sorted(keys, key=self.rank_key)

    def stats(self):
        return {
            "n_constraints": len(self.corder),
            "n_funcs": len(self.funcs),
            "n_read": sum(1 for st in self.funcs.values() if st.read),
            "n_judged": sum(1 for st in self.funcs.values() if st.judged),
            "n_supported_cids": len([c for c in self.corder
                                     if self.cov(c, "certified")]),
            "n_unresolved": len(self.unresolved("certified")),
            "n_downgraded": len(self.downgraded),
            "n_retracted_events": len(self.retracted),
            "n_retracted_cids": sum(len(r["cids"]) for r in self.retracted),
            "n_paused": sum(1 for st in self.funcs.values()
                            if st.status == ST_PAUSED),
            "n_resumed": sum(1 for st in self.funcs.values()
                             if st.status == ST_RESUMED),
        }

    # ---------- H1 指标 ----------
    def h1_metrics(self, seed=0):
        """H1 的三个数：verbatim_rate / verbatim_and_relevant_rate / 打乱对照。

        口径（Lead 2026-11-09 裁定）:
          分母 = 声明为 support/counter 的判断条数（unknown 不计）
          verbatim_rate                 过闸且逐字核验通过的比例
          verbatim_and_relevant_rate    **H1 本体**：过闸 且 evidence 与所判 cid
                                        的约束有可复核相关性的比例
          counter_relevant_rate         counter 子集的 latter 值，要求 >= 0.60
          打乱配对 gap                  真配对 − 打乱配对；< 0.10 则 H1 作废
        """
        claims = []
        for st in self.funcs.values():
            for cl in st.claims:
                c = self.cons.get(cl["cid"])
                kept, reason = gate(cl["verdict"], cl["evidence"], cl["body"])
                claims.append({
                    "constraint": c,
                    "evidence": cl["evidence"],
                    "verdict": cl["verdict"],
                    "kept": kept == cl["verdict"] and cl["verdict"] in (
                        V_SUPPORT, V_COUNTER),
                    "reason": reason,
                })
        decided = [c for c in claims
                   if c["verdict"] in (V_SUPPORT, V_COUNTER)]
        n_dec = len(decided)
        n_verb = sum(1 for c in decided if c["kept"])
        n_rel = sum(1 for c in decided
                    if c["kept"] and relevance_of(c["evidence"], c["constraint"]) > 0)
        cnts = [c for c in decided if c["verdict"] == V_COUNTER]
        # **分母必须与分子同口径**（2026-11-10 Lead 复核指出）。
        # 分子要求 c["kept"]（过闸门），分母若用 len(cnts)（全部 counter），
        # 算的是「过闸且相关 / 全部 counter」——与 H1-b' 那个错误完全同型。
        # 协议 §4.1 第 526 行：「rel_rate 的分母是通过闸门的判断数……这一条写死，
        # 防止事后挑分母」。H1-f 是 verbatim_and_relevant_rate 的 counter 子集，
        # 分母同理应为「过闸门的 counter 数」。
        cnts_kept = [c for c in cnts if c["kept"]]
        n_cnt_rel = sum(1 for c in cnts_kept
                        if relevance_of(c["evidence"], c["constraint"]) > 0)
        sh = h1_shuffle_test(decided, seed=seed)
        return {
            "n_responsible_not_responsible": n_dec,
            "n_verbatim": n_verb,
            "n_verbatim_and_relevant": n_rel,
            "verbatim_rate": round(n_verb / n_dec, 4) if n_dec else None,
            # 分母 = 过闸门数（协议 §4.1）；旧值保留在 _wrong_den 便于追溯
            "verbatim_and_relevant_rate": (round(n_rel / n_verb, 4)
                                           if n_verb else None),
            "verbatim_and_relevant_rate_wrong_den": (round(n_rel / n_dec, 4)
                                                     if n_dec else None),
            "n_not_responsible": len(cnts),
            "n_not_responsible_kept": len(cnts_kept),
            "not_responsible_relevant_rate": (
                round(n_cnt_rel / len(cnts_kept), 4) if cnts_kept else None),
            "not_responsible_relevant_rate_wrong_den": (
                round(n_cnt_rel / len(cnts), 4) if cnts else None),
            "h1_rule": ("verbatim_and_relevant_rate >= 0.40 且 打乱 gap >= 0.10 "
                        "且 not_responsible_relevant_rate >= 0.60"),
            "shuffle": sh,
            "h1_shuffle_gap": round(sh["gap"], 4),
            "h1_verdict": ("invalid_no_discrimination"
                           if (sh["gap"] < 0.10 and n_dec)
                           else ("insufficient_n" if n_dec < 5 else "ok")),
        }


# ---------------------------------------------------------------- 五动作引擎
class ActionEngine:
    """五动作判据的执行器。判据全部写死，没有任何概率或模型参与。

    分两个阶段，因为 2 次调用封顶下这两个阶段能观测到的东西不同：

      pre_judge   证据为空。此时 continue / switch / expand 决定**读序与读集合**，
                  这是本轮唯一真正改变输出的地方（读集合决定第 2 次判断看到什么）。
      post_judge  证据已到。此时只有 pause / expand 有意义：
                  · pause 决定分支是否暂停（并记录 pause_reason，供结算阶段 resume）
                  · expand 只能往候选池里加槽位，**不可能产生新证据**
                  · continue / switch 被显式跳过——再读新函数也没有判断可拿，
                    让它们跑只会在日志里制造假动作（见 finish_report 的
                    post_judge_skipped）。
    """

    def __init__(self, world, state, enable=(), reader=None,
                 expand_trigger=None, requery_enabled=None,
                 max_steps=400, expand_per_route=3,
                 max_expand_cids=6, max_expand_added=12, layer="claimed"):
        self.world = world
        self.st = state
        self.enable = set(enable)
        self.reader = reader
        self.max_steps = max_steps
        self.expand_per_route = expand_per_route
        self.max_expand_cids = max_expand_cids
        self.max_expand_added = max_expand_added
        self.layer = layer

        self.cands = {}            # key -> world 函数字典
        self.read_keys = set()
        self.read_seq = []         # 读取顺序（有序，供第 2 次调用编号 F1..Fn）
        self.paused_files = {}     # path -> set(cid)
        self.current = None
        self.expand_exhausted = set()
        self.expand_added = 0
        self.expand_used_cids = []
        self.requery_added = 0     # by_requery 路由累计并入的候选数（可审计）
        # 2026-11-10 task-14：这两个是**按臂**配置，默认取全局值以保持历史行为。
        # 只有 R5/R5s 会传新值；R3/R3s/R3p 一个字节都不变（验收第 5 项）。
        self.expand_trigger = (EXPAND_TRIGGER if expand_trigger is None
                               else expand_trigger)
        self.requery_enabled = (REQUERY_ENABLED if requery_enabled is None
                                else requery_enabled)
        self.log = []
        self.step_count = 0
        self.post_judge_skipped = []
        # R3p 专用：给**未读候选**加一个证据传播项。None = 不传播（A1–A4 / R3 / R3s）。
        # 只影响本引擎的选读打分，**不改** M8State.value / rank（预注册不可动）。
        self._propagator = None

    # ---------- 选读打分（预注册 value + 可选传播项） ----------
    def set_propagator(self, fn):
        """R3p 专用。fn(key) -> 浮点增量，只作用于未读候选。

        为什么必须单独一项而不是改 W_*：W_* 是预注册权重，改它等于事后调参。
        传播是一个**额外的、可关闭的**通道，R3p 减 R3pd 才是它的净价值。
        """
        self._propagator = fn

    def score(self, key):
        """选读用的分数 = 预注册 value(f) + 传播项（未开传播时传播项不存在）。"""
        base = self.st.value(key, self.layer)
        if self._propagator is None:
            return base
        return base + self._propagator(key)

    # ---------- 候选管理 ----------
    def add(self, f):
        key = (f["path"], f["qname"])
        if key in self.cands:
            return False
        self.cands[key] = f
        self.st.auto_link(f)
        return True

    def add_many(self, fs):
        return sum(1 for f in fs if self.add(f))

    def key(self, f):
        return (f["path"], f["qname"])

    def _unread(self):
        return [k for k in self.cands if k not in self.read_keys]

    def _usable(self):
        return [k for k in self._unread()
                if self.st.funcs[k].status != ST_PAUSED]

    # ---------- 驱动 ----------
    def _priority(self, phase):
        """各阶段可执行的动作及其尝试顺序。

        pre_judge / multi_round  **证据尚不能改写已有读序**，但这两个阶段是
        「下一次读谁」的唯一决定点，故 expand/continue/switch 全开。
        两个阶段用同一套优先级：多轮的每一轮都等价于一次新的 pre_judge，
        只是此时状态里已经积累了前几轮的证据。这正是「累积改变搜索范围」
        的落点，若这里不给 continue/switch，多轮就退化成「按 BM25 补读」。
        """
        if phase in ("pre_judge", "multi_round"):
            return (ACT_EXPAND, ACT_CONTINUE, ACT_SWITCH, ACT_PAUSE)
        return (ACT_PAUSE, ACT_EXPAND)

    def _one(self, phase):
        for a in self._priority(phase):
            if a not in self.enable:
                continue
            rec = self._apply(a, phase)
            if rec is not None:
                return rec
        return None

    def run(self, phase, max_reads=0):
        """推进动作直到无动作可执行或读预算用尽。返回本阶段读到的 key 顺序。"""
        reads = []
        for _ in range(self.max_steps):
            self.step_count += 1
            rec = self._one(phase)
            if rec is None:
                break
            rec["seq"] = len(self.log) + 1
            self.log.append(rec)
            if max_reads > 0 and self.current and self.current not in self.read_keys:
                body = self.read_now(self.current)
                rec["read"] = {"path": self.current[0], "qname": self.current[1],
                               "chars": len(body or "")}
                reads.append(self.current)
                if len(reads) >= max_reads:
                    break
        if phase != "pre_judge":
            for a in (ACT_CONTINUE, ACT_SWITCH):
                if a in self.enable:
                    self.post_judge_skipped.append(
                        {"action": a, "reason": "no_judgment_left_in_budget"})
        return reads

    # ---------- 读取（唯一出口，保证状态与账本同步） ----------
    def read_now(self, key):
        """读一个候选的函数体，并同步状态。读源码一律走 world.read_function，
        由 P1World 记账（funcs_read / chars_read）。这里**不重复记账**。"""
        if key in self.read_keys:
            return ""
        f = self.cands[key]
        body = self.reader(f) if self.reader else ""
        self.read_keys.add(key)
        self.read_seq.append(key)
        fs = self.st.funcs[key]
        fs.read = bool(body)
        fs.status = ST_INSPECTED if body else ST_UNCHECKED
        if body:
            fs.body_raw = body
            fs.body_norm = norm_ws(body).lower()
            self.st.auto_link(f, body=body)
        return body

    # ---------- 动作实现 ----------
    def _rec(self, action, phase, cids=(), reason="", detail=None):
        key = self.current
        has = key in self.st.funcs
        terms = self.st.value_terms(key, self.layer) if has else None
        return {
            "phase": phase,
            "action": action,
            "current": list(key) if key else None,
            "cids": list(cids),
            "reason": reason,
            # value 是**预注册**的 value(f)，score 是选读实际用的分（= value + 传播项）。
            # 两者都记，才能复核「传播到底改了什么」而不需要重跑。
            "value": round(self.st.value(key, self.layer), 6) if has else None,
            "score": round(self.score(key), 6) if has else None,
            "value_terms": terms,
            "detail": detail or {},
        }

    def _act_continue(self, phase):
        """同文件内仍有未读、且 linked 到 unresolved 的函数。"""
        if not self.current or self.current not in self.cands:
            return None
        cur = self.cands[self.current]
        unres = set(self.st.unresolved(self.layer))
        pool = [k for k in self._usable()
                if self.cands[k]["path"] == cur["path"]
                and k != self.current
                and (self.st.funcs[k].linked & unres)]
        if not pool:
            return None
        pick = max(pool, key=lambda k: (self.score(k),
                                        -self.st.funcs[k].s0_rank))
        self.current = pick
        self.st.funcs[pick].status = ST_QUEUED
        return self._rec(ACT_CONTINUE, phase,
                         cids=sorted(self.st.funcs[pick].linked & unres),
                         reason="same_file_unread_linked_to_unresolved",
                         detail={"file": cur["path"], "picked": list(pick)})

    def _act_pause(self, phase):
        """f linked 的全部 cid 已被**别的**函数判 responsible，且 f 自己未被判
        responsible → 暂停该分支（这个文件不是要改的地方）。

        v2 语义下的改动点：旧版是「有 counter 就不暂停」，新版必须改成
        「**自己被判 responsible 就不暂停**」。理由：旧 counter 表示「反驳该假设
        在此处成立」，而「我这里是目标」在旧语义里由 support 表达；新语义把两件事
        分到两个键上，若照抄旧判断，一个**已被判为要改的函数**反而会被暂停——
        那会把定位目标直接剪掉。
        """
        if not self.current or self.current not in self.cands:
            return None
        st = self.st.funcs[self.current]
        if not st.read or st.status == ST_PAUSED or not st.linked:
            return None
        src = st.claimed if self.layer == "claimed" else st.verified
        if src[V_RESPONSIBLE]:
            return None
        covered = []
        for cid in st.linked:
            others = self.st.cov(cid, layer=self.layer, exclude=self.current)
            if not others:
                return None
            covered.append(cid)
        st.status = ST_PAUSED
        st.pause_reason = set(st.linked)
        self.paused_files.setdefault(st.path, set()).update(st.linked)
        for k in self.cands:
            if (self.cands[k]["path"] == st.path and k not in self.read_keys
                    and self.st.funcs[k].status != ST_PAUSED):
                self.st.funcs[k].status = ST_PAUSED
        return self._rec(ACT_PAUSE, phase, cids=sorted(st.linked),
                         reason="linked_cids_responsible_elsewhere_self_not_responsible",
                         detail={"pause_reason": sorted(st.pause_reason),
                                 "file": st.path})

    def _act_switch(self, phase):
        """存在未读候选 value 严格高于 current。"""
        pool = [k for k in self._usable() if k != self.current]
        if not pool:
            return None
        cur_val = self.score(self.current) if self.current else -1e18
        best = max(pool, key=lambda k: (self.score(k),
                                        -self.st.funcs[k].s0_rank))
        bv = self.score(best)
        if bv <= cur_val + VALUE_EPS:
            return None
        prev = self.current
        self.current = best
        self.st.funcs[best].status = ST_QUEUED
        return self._rec(ACT_SWITCH, phase,
                         cids=sorted(self.st.funcs[best].linked),
                         reason="strict_value_advantage",
                         detail={"from": list(prev) if prev else None,
                                 "to": list(best),
                                 "from_value": round(cur_val, 6) if prev else None,
                                 "to_value": round(bv, 6)})

    def _expand_targets(self, unres):
        """按 EXPAND_TRIGGER 选要扩的 cid。

        旧判据 never_linked 实测 6/6 题恒假（每个 cid 都有 16–20 个 linked 候选），
        expand 因此从开始就永久失效。新判据只要求「没有**未读**候选挂着它」。
        """
        if self.expand_trigger == EXPAND_TRIGGER_NEVER_LINKED:
            linked_all = set()
            for k in self.cands:
                linked_all |= self.st.funcs[k].linked
            return [c for c in unres
                    if c not in linked_all and c not in self.expand_exhausted]
        # no_unread_linked：只数**未读**候选的 linked
        unread_linked = set()
        for k in self.cands:
            if k in self.read_keys:
                continue
            unread_linked |= self.st.funcs[k].linked
        return [c for c in unres
                if c not in unread_linked and c not in self.expand_exhausted]

    def _act_expand(self, phase):
        """unresolved 中存在没有未读候选挂着的 cid → 多路扩。"""
        if self.expand_added >= self.max_expand_added:
            return None
        if len(self.expand_used_cids) >= self.max_expand_cids:
            return None
        unres = self.st.unresolved(self.layer)
        targets = self._expand_targets(unres)
        for cid in targets:
            routes = self._routes(cid)
            added = []
            for route, f in routes:
                if len(added) + self.expand_added >= self.max_expand_added:
                    break
                if self.add(f):
                    added.append({"route": route,
                                  "path": f["path"], "qname": f["qname"]})
                    if route == "by_requery":
                        self.requery_added += 1
            if added:
                self.expand_added += len(added)
                if cid not in self.expand_used_cids:
                    self.expand_used_cids.append(cid)
                self.st.link((added[0]["path"], added[0]["qname"]), cid)
                return self._rec(ACT_EXPAND, phase, cids=[cid],
                                 reason="unresolved_cid_without_any_linked_candidate",
                                 detail={"routes": added,
                                         "n_routes_available": len(routes)})
            self.expand_exhausted.add(cid)
        return None

    def _requery_route(self, cid):
        """第 4 路：用该 cid 的 anchors+expected 重拼 query，**对全仓重算 BM25**。

        为什么必须有这一路（Lead 2026-11-10 缺陷 B）：原三路（by_file / by_name /
        sibling）全从**已存在的关系**取，候选池在 call1 之前就定死，
        证据再多也不会改变池。这条是「第⑦步回到第②步」的唯一通路。

        零模型调用：只做词项打分，账本记 retrievals。
        """
        if not self.requery_enabled:
            return []
        c = self.st.cons[cid]
        toks = self._requery_terms(c)
        if not toks:
            return []
        world = self.world
        base_pool = getattr(world, "_p0", None)
        if base_pool is None:
            return []
        funcs = getattr(base_pool, "functions", None) or []
        if not funcs:
            return []
        try:
            import pool as _P
            from collections import Counter as _C
            cnts, lens = [], []
            for f in funcs:
                tk = _P.tokenize_text("%s %s" % (f.get("qname") or "",
                                                 f.get("symbol") or ""))
                cnts.append(_C(tk))
                lens.append(max(1, len(tk)))
            bm = _P.BM25(cnts, lens)
            sc = bm.score_query(toks)
        except Exception:
            return []
        # 已读的、已在候选里的都不再返回（expand 的语义是「扩进新候选」）
        order = sorted(range(len(funcs)), key=lambda i: (-sc[i], i))
        out = []
        for i in order[: REQUERY_TOP_N * 4]:
            f = funcs[i]
            k = (f["path"], f["qname"])
            if k in self.read_keys or k in self.cands:
                continue
            out.append(("by_requery", f))
            if len(out) >= REQUERY_TOP_N:
                break
        return out

    def _requery_terms(self, c):
        """从约束拼 query 词项：anchors + expected 的标识符词元。"""
        anchor_keys = set()
        for a in (c.anchors or []):
            anchor_keys.add(str(a))
        toks = []
        seen = set()
        for s in list(c.anchors or []) + [c.expected or "", c.actual or ""]:
            for t in str(s).replace("(", " ").replace(")", " ").replace(",", " ").split():
                t = t.strip(".:;'\"`[]{}")
                if len(t) < REQUERY_MIN_TOKEN_LEN:
                    continue
                if t in LEX_COMMON:
                    continue
                tl = t.lower()
                if tl in seen:
                    continue
                seen.add(tl)
                toks.append(t)
        # anchors 词元排前面（权重不由位置决定，这里只是让结果可复现）
        return toks[:24]

    def _routes(self, cid):
        """多路扩。原三路只从已存在的关系取；第 4 路 by_requery 会重算全仓 BM25。

        (a) by_file：该 cid 的 trigger/source_span 里提到的 .py 文件
        (b) by_name：该 cid 的 anchors（名字锚点，与 p1_access.by_name 同构匹配）
        (c) 兄弟：当前函数所属类内的兄弟（containment）
        (d) by_requery：约束重检索全仓（仅 REQUERY_ENABLED 时）
        """
        c = self.st.cons[cid]
        out = []
        seen = set()
        for p in self._paths_mentioned(c):
            for f in self.world.by_file(p)[: self.expand_per_route]:
                k = self.key(f)
                if k not in seen:
                    seen.add(k)
                    out.append(("by_file", f))
        for a in c.anchors:
            for f in self.world.by_name(str(a))[: self.expand_per_route]:
                k = self.key(f)
                if k not in seen:
                    seen.add(k)
                    out.append(("by_name", f))
        if self.current and self.current in self.cands:
            cur = self.cands[self.current]
            try:
                sibs = self.world.containment(cur).get("siblings") or []
            except Exception:
                sibs = []
            for s in sibs[: self.expand_per_route]:
                f = self.world.function(s.get("path"), s.get("qname"))
                if f is None:
                    continue
                k = self.key(f)
                if k not in seen:
                    seen.add(k)
                    out.append(("sibling", f))
        # (d) 第 4 路：约束重检索全仓（唯一能改变候选池边界的通路）
        for route, f in self._requery_route(cid):
            k = self.key(f)
            if k not in seen:
                seen.add(k)
                out.append((route, f))
        return out

    def _paths_mentioned(self, c):
        out = []
        for h in PY_PATH_RE.findall(c.text or ""):
            h = h.strip().lstrip("./")
            if not h:
                continue
            for p in getattr(self.world, "paths", []) or []:
                if (p == h or p.endswith("/" + h)) and p not in out:
                    out.append(p)
        return out

    def _apply(self, action, phase):
        if action == ACT_CONTINUE:
            return self._act_continue(phase)
        if action == ACT_PAUSE:
            return self._act_pause(phase)
        if action == ACT_SWITCH:
            return self._act_switch(phase)
        if action == ACT_EXPAND:
            return self._act_expand(phase)
        return None

    # ---------- 结算：resume ----------
    def resume_pass(self):
        """结算阶段：pause_reason 里至少一条 cid 重新 unresolved → 恢复分支。

        只在认证层跑。能触发的两个来源（都由程序给出，不由模型给出）：
          1. 证据闸门把某条 support 降级 → 该 cid 重新 unresolved
          2. Rule W 把某函数的 support 撤销 → 该 cid 重新 unresolved
        """
        if ACT_RESUME not in self.enable:
            return []
        unres = set(self.st.unresolved("certified"))
        out = []
        for path, cids in list(self.paused_files.items()):
            back = cids & unres
            if not back:
                continue
            targets = []
            for k, f in self.cands.items():
                if f["path"] != path:
                    continue
                fs = self.st.funcs[k]
                if fs.status == ST_PAUSED:
                    fs.status = ST_RESUMED
                    targets.append(list(k))
            self.paused_files.pop(path, None)
            rec = {
                "phase": "certify",
                "action": ACT_RESUME,
                "current": None,
                "cids": sorted(back),
                "reason": "pause_reason_cid_became_unresolved_again",
                "value": None,
                "value_terms": None,
                "detail": {"file": path, "resumed": targets,
                           "pause_reason_was": sorted(cids)},
            }
            rec["seq"] = len(self.log) + 1
            self.log.append(rec)
            out.append(rec)
        return out



    # ---------- 汇报 ----------
    def finish_report(self):
        counts = {a: 0 for a in ACTIONS}
        by_phase = {}
        for r in self.log:
            counts[r["action"]] = counts.get(r["action"], 0) + 1
            by_phase.setdefault(r["phase"], {}).setdefault(r["action"], 0)
            by_phase[r["phase"]][r["action"]] += 1
        return {
            "action_counts": counts,
            "actions_by_phase": by_phase,
            "n_actions": len(self.log),
            "n_read": len(self.read_keys),
            "read_order": [list(k) for k in self.read_keys],
            "n_candidates": len(self.cands),
            "expand_added": self.expand_added,
            "expand_cids": list(self.expand_used_cids),
            "expand_exhausted_cids": sorted(self.expand_exhausted),
            "paused_files": {p: sorted(c) for p, c in self.paused_files.items()},
            "post_judge_skipped": self.post_judge_skipped,
        }
