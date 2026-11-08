"""M5：Rivet —— 固定预算下的上下文效用保持（零调用）。

复现的是**阶段③（候选组织）/ ④（源码检查）之间的预算裁剪**，
不是 Rivet 的完整系统。

Rivet 的核心主张：在固定 token 预算下，**哪些上下文进入模型**比总量更重要；
它通过「效用保持」的裁剪，让有限预算覆盖更多有用信息，而不是简单截断。

本框架里预算的单位是「输出名额（函数数）」与「读取行数」，两者都在此模块内计。
实现的裁剪规则（可独立开关）：

  span_cap      单函数最多读多少行（避免一个大函数吃掉全部预算）
  marginal_gain 当一个函数的剩余可读行数很少时，优先把它读完（读完成本低、效用高）
                反之，一个函数若还要读很多行才能覆盖，则先跳过

两者都只用池内已有的 `start`/`end`/`s0_rank` 与行数，不引入新分数。

**与 M3 的区别**：M3 改的是「哪些文件/函数被展示」；M5 改的是
「在名额固定后，每个函数实际读多少行」。二者可叠加，是后续组合实验的候选。
"""
from __future__ import annotations

from mechanism import Mechanism, register


class RivetBudget(Mechanism):
    def __init__(self):
        super().__init__(
            mid="M5",
            name="固定预算下的上下文效用保持",
            paper="Rivet",
            stage="S4",
            calls="none",
            note="名额固定后，按边际成本决定每个函数读多少行",
            params={"span_cap": 120, "marginal_gain": True},
        )

    def run(self, pool, q_terms, text, budget=10,
            span_cap=120, marginal_gain=True):
        cands = list(pool)[:max(budget * 4, budget)]
        if marginal_gain:
            # 边际收益：预计可读行数 = min(函数行数, span_cap)
            # 优先选「读满成本低」的（行数 <= span_cap），这类函数能完整读入
            def key(c):
                n = c["end"] - c["start"] + 1
                full = 1 if n <= span_cap else 0
                return (-full, c["s0_rank"])
            cands.sort(key=key)
        out = cands[:budget]
        # 附件：每个函数实际计划读取的行数（供阶段④消费）
        self.last_reads = [{"path": c["path"], "qname": c["qname"],
                            "start": c["start"],
                            "end": min(c["end"], c["start"] + span_cap - 1)}
                           for c in out]
        return [(c["path"], c["qname"]) for c in out]


@register
class M5(RivetBudget):
    pass
