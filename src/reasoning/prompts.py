"""提示词模板与符号紧凑描述。

## 两份提示，一个原则

两次调用都只给**结构化事实**，不给「请挑一个」这类开放式请求。
原因是开放请求会让模型直接给答案，而答案里没有可核验的证据；
证据闸门就无从施展，机制退化成一次 rerank。

## compact_symbol 的取舍

每符号约 220 字符：路径、符号名、行跨度、文件内名次、所属类、截断签名。
**不发原始源码**——这是刻意的成本选择。50 个符号约 2K token。

必须如实记录的限制：候选池中位 197 个函数，但只描述前 50 个，
故起始符号的可见面 = 50/197 约 25%。这不是缺陷，是预算约束，
但报告里必须写明，否则「模型选错了起点」会被误读成模型能力问题。
"""
from __future__ import annotations

from typing import Sequence

from ..evidence.state import Constraint

BODY_OPEN = chr(96) * 3 + "python"
BODY_CLOSE = chr(96) * 3

MAX_SYMBOL_CHARS = 220
SIG_MAX_CHARS = 110
ISSUE_MAX_CHARS = 3000

NL = chr(10)

SCHEMA_PLAN = (
    '{"constraints":[{"cid":"C1","trigger":"...","actual":"...",'
    '"expected":"...","anchors":["foo.bar"],"source_span":"..."}],'
    '"start_symbol":"S3","relation":"contain","edit_hypothesis":"..."}'
)

SCHEMA_JUDGE = (
    '{"judgments":[{"func":"F1","cid":"C1",'
    '"verdict":"responsible","evidence":"..."}]}'
)


def compact_symbol(path: str, qname: str, start=None, end=None,
                   in_file_rank=None, cls_qname: str = None,
                   sig: str = "") -> str:
    """一个符号的紧凑描述。控制在约 220 字符。"""
    parts = ["path=%s" % path, "symbol=%s" % qname]
    if start is not None and end is not None:
        parts.append("lines=%s-%s" % (start, end))
    if in_file_rank is not None:
        parts.append("in_file_rank=%s" % in_file_rank)
    if cls_qname:
        parts.append("class=%s" % cls_qname)
    if sig:
        parts.append("sig=%s" % " ".join(sig.split())[:SIG_MAX_CHARS])
    return " | ".join(parts)[:MAX_SYMBOL_CHARS]


def plan_prompt(issue_text: str, symbols: Sequence[str]) -> str:
    """第 1 次调用：拆约束 + 选起点 + 关系 + 编辑假设。

    为什么合成一次：预算只有 2 次。约束与规划都需要理解同一段 issue，
    拆成两次就是把一半预算花在理解同一段文字上。
    """
    desc = NL.join("[S%d] %s" % (i, s) for i, s in enumerate(symbols, 1))
    lines = [
        "你是仓库级缺陷定位的分析器。请从 issue 中拆出可逐条复核的约束，",
        "并做一次定位规划。约束是「修复前代码必须满足什么、修复后必须变成什么」，",
        "不是对缺陷位置的主观猜测。",
        "",
        "1. constraints：2 到 5 条。每条包含",
        "   cid        约束编号，用 C1、C2……",
        "   trigger    在什么条件下这条约束适用",
        "   actual     修复前代码的行为",
        "   expected   修复后应有的行为",
        "   anchors    从 issue 原文里逐字摘出的代码标识符（函数名、类名、",
        "              属性名、文件名、点号路径），用于把约束关联到候选符号。",
        "              anchor 必须是 issue 里真的出现过的字符串，",
        "              不得改写、不得臆造。至少 1 个。",
        "   source_span  issue 中被引用的原始片段",
        "2. start_symbol：最可能包含缺陷的候选符号编号（如 S3）",
        "3. relation：从该起始符号继续检查时的关系，contain / import / none",
        "4. edit_hypothesis：一句话描述可能的修改",
        "",
        "只输出 JSON：",
        SCHEMA_PLAN,
        "",
        "## issue",
        (issue_text or "")[:ISSUE_MAX_CHARS],
        "",
        "## 候选符号（紧凑描述）",
        desc,
    ]
    return NL.join(lines)


def judge_prompt(issue_text: str, constraints: Sequence[Constraint],
                 blocks: Sequence[str], hypothesis: str = "") -> str:
    """第 2 次调用：逐 (函数, 约束) 判责任 + 逐字证据。

    blocks 已由调用方拼好（含 F1..FK 编号与源码围栏），
    本函数只负责把 issue、约束、函数块按固定顺序拼起来。
    **顺序固定**是必要的：任何顺序变化都会让两臂的提示不同，
    臂间差异就混进了提示差异。
    """
    clines = []
    for c in constraints:
        clines.append("[%s] trigger=%s | actual=%s | expected=%s"
                      % (c.cid, c.trigger, c.actual, c.expected))
    lines = [
        "你是仓库级缺陷定位的审查器。下面给出 issue、若干可复核约束，",
        "以及若干真实函数。请判断每个函数与每条约束的关系。",
        "",
        "verdict 只能是下面三者之一：",
        "  responsible      该函数就是这条约束所指的实现位置",
        "  not_responsible  明确不是",
        "  unknown          证据不足，无法判断",
        "",
        "evidence 必须是从该函数体里逐字复制的一行或一段代码，",
        "不得改写、不得概括、不得引用别处。审核会逐字核对，",
        "对不上的判断一律作废。",
        "",
        "只输出 JSON：",
        SCHEMA_JUDGE,
        "",
        "## issue",
        (issue_text or "")[:ISSUE_MAX_CHARS],
        "",
        "## 约束",
        NL.join(clines),
    ]
    if hypothesis:
        lines.extend(["", "## 编辑假设", hypothesis])
    lines.extend(["", "## 函数"])
    lines.extend(blocks)
    return NL.join(lines)
