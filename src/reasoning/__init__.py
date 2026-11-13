"""L7 模型理解与判断。

## 唯一的模型访问出口

全系统只有 client.py 能发 HTTP 请求。这不是风格问题：
模型调用的 token 账本必须唯一，否则「成本」无从核对。

## 两个调用，一个都不许加

  第 1 次  plan.py   拆约束 + 选起始符号 + 关系 + 编辑假设
  第 2 次  judge.py  逐 (函数, 约束) 判责任 + 逐字证据

调用上限 = 1 + rounds，由 ArmSpec 预注册。多轮臂 1+4=5 次。
这不是可调参数：加一次调用会改变全部成本读数的可比性。

## 模型不给排序

排序是 evidence 层的职责。让模型排序等于把证据状态降级成一次重排，
整个机制会退化成纯 rerank——那是另一条已被测为无效的路。
"""

from .client import LLMClient, CallUsage, CallError
from .prompts import compact_symbol, plan_prompt, judge_prompt, BODY_OPEN, BODY_CLOSE
from .plan import plan as make_plan, parse_constraints, PlanResult
from .judge import judge, parse_judgments, JudgeResult

__all__ = [
    "LLMClient", "CallUsage", "CallError",
    "compact_symbol", "plan_prompt", "judge_prompt", "BODY_OPEN", "BODY_CLOSE",
    "make_plan", "parse_constraints", "PlanResult",
    "judge", "parse_judgments", "JudgeResult",
]
