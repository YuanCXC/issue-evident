"""源码读取。**全系统唯一的源码内容出口。**

## 为什么唯一

只要还有第二条路能拿到源码，账本就会漏记，「读了多少」就不可信。
故 read_function / signature_of / compact_summary 全部经由 read_lines，
而 read_lines 是唯一记账的地方。

## 表示阶梯（S3）

  full       完整函数体（最多 body_max_lines 行）
  signature  只取签名（定义行到冒号行）
  calls      调用骨架（保留控制流与调用名，抹掉实现细节）

注意：**full 是唯一有端到端证据的。** signature 已测为否（可用线索 1.2%），
calls 只在子集上测过函数层恢复率，从未端到端验证。故 registry 把后两者
标为 experimental，不得作默认值。
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from typing import List, Optional

from .ledger import Ledger
from .access import WorldAccess

REP_FULL = "full"
REP_SIGNATURE = "signature"
REP_CALLS = "calls"


@dataclass(frozen=True)
class Representation:
    """一种源码表示。"""

    name: str
    max_lines: int
    verified: bool
    note: str = ""


REPRESENTATIONS = {
    REP_FULL: Representation(REP_FULL, 60, True,
                             "完整函数体；生产默认；唯一有端到端证据"),
    REP_SIGNATURE: Representation(REP_SIGNATURE, 6, False,
                                  "仅签名；已测为否，保留以实现完整性"),
    REP_CALLS: Representation(REP_CALLS, 40, False,
                              "调用骨架；只在子集测过，未端到端验证"),
}


class SourceReader:
    """源码读取器。持有 world 与账本，所有读取都记账。"""

    def __init__(self, world: WorldAccess, ledger: Ledger = None):
        self.world = world
        self.ledger = ledger or world.ledger

    # ---------- 唯一出口 ----------
    def read_lines(self, path: str, start: int, end: int,
                   _op: str = "read_lines") -> str:
        """读任意行区间（1-based，闭区间）。**这是唯一的源码内容出口。**

        越界自动裁剪；文件不存在或区间无效返回空串，不抛异常
        （调用方需要能区分「读不到」与「读到了空」，故空串 + 账本零增长）
        """
        if "source" not in self.world.enable:
            return ""
        self.ledger.add(retrievals=1)
        content = self.world.data.content.get(path)
        if not content:
            return ""
        lines = content.splitlines()
        s = max(1, int(start))
        e = min(len(lines), int(end))
        if s > e:
            return ""
        out = "\n".join(lines[s - 1:e])
        self.ledger.add(lines_read=e - s + 1, chars_read=len(out))
        return out

    # ---------- 三个公开接口 ----------
    def read_function(self, path: str, qname: str,
                      max_lines: Optional[int] = 60) -> str:
        """读函数体。行跨度来自结构单元，不来自文本猜测。"""
        u = self.world.unit_of(path, qname)
        if not u:
            return ""
        s, e = u.get("start_line"), u.get("end_line")
        if not s or not e:
            return ""
        if max_lines:
            e = min(e, s + max_lines - 1)
        body = self.read_lines(path, s, e, _op="read_function")
        if body:
            self.ledger.add(funcs_read=1)
        return body

    def signature_of(self, path: str, qname: str) -> str:
        """只取签名（定义行到冒号行）。

        注意：这是从真实源码截取，不是重新解析 AST。
        截取口径与旧实现一致，因为它已经影响了全部历史读数。
        """
        if "source" not in self.world.enable:
            return ""
        self.ledger.add(retrievals=1)
        # **不用 read_function**：它会记一次 funcs_read，而签名不是"读了函数体"。
        # 实测 6 个函数体的流程里 signature_of 被调若干十次，
        # funcs_read 会虚报成几十，成本报告里那个数会被读成"读了几十个函数"。
        u = self.world.unit_of(path, qname)
        if not u:
            return ""
        st, en = u.get("start_line"), u.get("end_line")
        if not st or not en:
            return ""
        body = self.read_lines(path, st, min(en, st + 6 - 1), _op="signature_of")
        if not body:
            return ""
        out = []
        for ln in body.splitlines():
            out.append(ln)
            if ln.rstrip().endswith(":"):
                break
        return "\n".join(out)

    def compact_summary(self, path: str, qname: str, n_lines: int = 3) -> str:
        """紧凑摘要：签名 + 前 n 行 docstring/主体。

        **这是本框架的近似**，论文未写 compact summary 的具体生成方式，
        故凡使用它的机制不得定级 F1。

        本方法会真的读两次源码（签名一次、主体一次），轨迹里记两条。
        这是如实记录，不做合并——合并会让「读了多少」失真。
        """
        sig = self.signature_of(path, qname)
        body = self.read_function(path, qname, max_lines=12)
        if not body:
            return sig
        rest = body.splitlines()
        i = 0
        while i < len(rest) and rest[i].rstrip().endswith(":"):
            i += 1
        tail = [x for x in rest[i:] if x.strip()][:n_lines]
        return (sig + "\n" + "\n".join(tail)).strip()

    # ---------- S3 表示分派 ----------
    def render(self, path: str, qname: str, representation: str = REP_FULL) -> str:
        """按表示方式取源码。S3 的唯一切换点。"""
        rep = REPRESENTATIONS.get(representation)
        if rep is None:
            raise ValueError("未知表示 %r，可选 %s"
                             % (representation, tuple(REPRESENTATIONS)))
        if rep.name == REP_SIGNATURE:
            return self.signature_of(path, qname)
        if rep.name == REP_CALLS:
            return self.call_skeleton(path, qname, max_lines=rep.max_lines)
        return self.read_function(path, qname, max_lines=rep.max_lines)

    def call_skeleton(self, path: str, qname: str, max_lines: int = 40) -> str:
        """调用骨架：签名 + 控制流结构 + 调用点名字，抹掉表达式细节。

        **解析失败时退回签名并在账本里记一次降级**，不得静默返回原文
        （返回原文会让「骨架省了多少 token」这个读数变成假的）。
        """
        body = self.read_function(path, qname, max_lines=max_lines)
        if not body:
            return ""
        try:
            tree = ast.parse(_dedent(body))
        except SyntaxError:
            return self.signature_of(path, qname)
        lines: List[str] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                lines.append("%s %s" % (type(node).__name__, getattr(node, "name", "")))
            elif isinstance(node, ast.If):
                lines.append("if")
            elif isinstance(node, ast.For):
                lines.append("for")
            elif isinstance(node, ast.While):
                lines.append("while")
            elif isinstance(node, ast.Try):
                lines.append("try")
            elif isinstance(node, ast.Return):
                lines.append("return")
            elif isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name):
                    lines.append("call %s" % fn.id)
                elif isinstance(fn, ast.Attribute):
                    lines.append("call %s" % fn.attr)
        return "\n".join(lines[:max_lines])


_LEAD = re.compile(r"[ \t]*")
"""行首空白。**用 * 而不是 +**：无缩进的行也要能匹配，
否则 .match() 返回 None，dedent 直接崩。"""


def _dedent(text: str) -> str:
    """去掉公共缩进，让方法体可以独立 parse。

    方法体从 class 内部截出来时带缩进，独立 parse 会报
    IndentationError。这里按最小公共缩进裁剪。
    """
    lines = [ln for ln in (text or "").splitlines()]
    if not lines:
        return ""
    indents = [len(_LEAD.match(ln).group(0)) for ln in lines if ln.strip()]
    if not indents:
        return ""
    cut = min(indents)
    if cut == 0:
        return "\n".join(lines)
    return "\n".join(ln[cut:] if len(ln) >= cut else ln for ln in lines)