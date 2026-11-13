"""函数行为描述抽取：把一段源码压成一行可比较的「行为 + 结构」摘要。

用途
----
LLM 函数层重排实验的输入。此前只给模型 qualified_name + 行数 + 文件内名次，
模型只能靠名字猜。CuraLoc（2610.31809）已证明不必发原始源码，
用紧凑的行为与结构描述即可。本模块生成那一行描述。

抽取规则（按优先级，取到的就停）
--------------------------------
1. 签名行：def 名与形参表，去掉默认值的复杂表达式
2. docstring 首句（到第一个句号/换行）
3. 首条实质语句：跳过 docstring 后的第一条非空、非注释、非 import 语句
   若该语句是 return，再接它的表达式（这是返回值语义，最强的行为信号）

硬约束
------
- 单条描述不超过 MAX_CHARS 字符，超出截断并加省略号。
- **绝不读 git patch / test_patch**：只读快照里的源码正文。
- 不改变任何既有模块的行为；本模块是纯函数集合。
"""
from __future__ import annotations

MAX_CHARS = 150
"""单条描述的最大字符数。约 45 token（按 3.3 字符/token 估）。"""

_SKIP_PREFIX = ("import ", "from ", "pass", "...", "#")
_STOP_CHARS = ("=", "(")


def _norm(s: str) -> str:
    return " ".join(s.split())


def _sig_line(first: str) -> str:
    """把 def 行压成单行签名，去掉默认值里的长表达式。"""
    t = _norm(first).rstrip(":")
    if len(t) <= 100:
        return t
    # 太长时只保留 def 名与形参个数，避免把一大坨默认值塞进提示
    i = t.find("(")
    j = t.rfind(")")
    if 0 < i < j:
        head = t[:i]
        params = [p for p in t[i + 1:j].split(",") if p.strip()]
        shown = ", ".join(params[:5])
        more = "" if len(params) <= 5 else ", ..."
        return "%s(%s%s)" % (head, shown, more)
    return t[:100]


def _first_sentence(text: str, cap: int = 120) -> str:
    """取 docstring 正文首句：到中文句号 / 英文句号+空格 / 换行。"""
    t = _norm(text)
    if not t:
        return ""
    cut = len(t)
    for mark in (". ", "。", "! ", "? "):
        i = t.find(mark)
        if i != -1:
            cut = min(cut, i + len(mark))
    return t[:min(cut, cap)].rstrip()


def describe(source: str, start: int, end: int, max_chars: int = MAX_CHARS) -> str:
    """从源码与行区间生成一行行为描述。取不到任何内容时返回空串。"""
    if not source or start is None or end is None:
        return ""
    lines = source.splitlines()
    s = int(start) - 1
    e = int(end)
    if s < 0 or e <= s or s >= len(lines):
        return ""
    body = lines[s:e]

    parts = []
    sig_done = False
    i = 0
    n = len(body)

    # ---- 1. 签名行 ----
    while i < n:
        raw = body[i]
        t = raw.strip()
        if not t:
            i += 1
            continue
        if t.startswith("@") or t.startswith("async def ") or t.startswith("def "):
            if t.startswith("def ") or t.startswith("async def "):
                parts.append(_sig_line(t))
                sig_done = True
            i += 1
            continue
        break

    if not sig_done:
        return ""

    # ---- 2. docstring 首句 ----
    doc_idx = -1
    while i < n:
        t = body[i].strip()
        if not t:
            i += 1
            continue
        if t.startswith('"""') or t.startswith("'''"):
            doc_idx = i
        break

    if doc_idx >= 0:
        q = body[doc_idx].strip()[:3]
        seg = [body[doc_idx].strip()[3:]]
        j = doc_idx
        if not (body[doc_idx].strip()[3:].rstrip().endswith(q) and
                len(body[doc_idx].strip()) > 6):
            j = doc_idx + 1
            while j < n and not body[j].strip().endswith(q):
                seg.append(body[j].strip())
                j += 1
            if j < n:
                seg.append(body[j].strip()[:-3])
        sent = _first_sentence(" ".join(x for x in seg if x))
        if sent:
            parts.append(sent)
        i = j + 1

    # ---- 3. 首条实质语句 ----
    stmt = ""
    while i < n:
        t = body[i].strip()
        if not t or t.startswith("#"):
            i += 1
            continue
        if t.startswith(_SKIP_PREFIX):
            i += 1
            continue
        stmt = t
        break

    if stmt:
        stmt = _norm(stmt).rstrip(":")
        # return 时接上表达式，这是返回值语义
        if stmt.startswith("return ") or stmt == "return":
            stmt = stmt[:90]
        else:
            stmt = stmt[:70]
        parts.append(stmt)

    out = " | ".join(p for p in parts if p)
    if len(out) > max_chars:
        out = out[:max_chars - 1].rstrip() + "…"
    return out


def describe_func(world, f, max_chars: int = MAX_CHARS) -> str:
    """对 P1World 的函数记录取描述。源码缺失时退回空串（不抛异常）。"""
    src = getattr(world, "content", {}).get(f.get("path"))
    if not src:
        return ""
    try:
        return describe(src, f.get("start"), f.get("end"), max_chars)
    except Exception:
        return ""
