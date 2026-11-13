"""成本账本。

## 为什么必须记账

只说「机制 X 提升 3pp」而不报它多读了 50 倍源码，等于把成本藏起来。
零调用基线的分数是「免费」的；有读取的机制必须配着成本一起看，否则不可比。

## 三类 token 必须分开

  read_tokens   读源码的量（按字符/4 粗估，不是精确 token）
  gen_prompt    送进模型的 prompt token（API 返回的真值）
  gen_output    模型输出 token（API 返回的真值）

**不得把 read_tokens 与 gen_prompt 相加后当作「总 token」对外报**：
两者一个是估算一个是真值，量纲不同。旧实现有 total_tokens_est 字段，
本层保留但明确标注它是估算，报告里必须分开写。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict


@dataclass
class Ledger:
    """单题的成本账本。每道题新建一个，不得跨题复用。"""

    retrievals: int = 0
    """结构/索引查询次数。"""

    gen_calls: int = 0
    gen_prompt_tokens: int = 0
    gen_output_tokens: int = 0
    embed_tokens: int = 0

    funcs_read: int = 0
    """读取的完整函数体个数。"""

    lines_read: int = 0
    chars_read: int = 0

    wall_s: float = 0.0

    def add(self, **kw):
        """累加。字段名写错立刻抛错，不得静默忽略。"""
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError("Ledger 无字段 %s" % k)
            setattr(self, k, getattr(self, k) + v)

    @property
    def read_tokens_est(self) -> int:
        """源码读取的 token 粗估。**是估算，不是真值。"""
        return self.chars_read // 4

    def summary(self) -> Dict:
        return {
            "retrievals": self.retrievals,
            "gen_calls": self.gen_calls,
            "gen_prompt_tokens": self.gen_prompt_tokens,
            "gen_output_tokens": self.gen_output_tokens,
            "embed_tokens": self.embed_tokens,
            "funcs_read": self.funcs_read,
            "lines_read": self.lines_read,
            "chars_read": self.chars_read,
            "read_tokens_est": self.read_tokens_est,
            "wall_s": round(self.wall_s, 3),
        }
