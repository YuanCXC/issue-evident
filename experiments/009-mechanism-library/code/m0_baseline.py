"""M0：零机制基线（框架自检用，非论文复现）。

作用：给出「不做任何组织、直接截断池」的参照值。
没有 M0，任何机制的分数都无法解释是高还是低。

这同时验证框架本身：M0 的输出必须逐题等于池的前 10 个，
且其召回应与既有 `G`（全仓 top-10）在同一量级（口径略有差异，
因为这里是在 U_200 池内截断，而 G 是直接全仓 top-10）。
"""
from __future__ import annotations

from mechanism import Mechanism, register


class Baseline(Mechanism):
    def __init__(self):
        super().__init__(
            mid="M0",
            name="零机制基线（池内直接截断）",
            paper="—",
            stage="S3",
            calls="none",
            note="不做任何组织或重排，仅取冻结池前 budget 个",
            params={},
        )

    def run(self, pool, q_terms, text, budget=10):
        return [(c["path"], c["qname"]) for c in list(pool)[:budget]]


@register
class M0(Baseline):
    pass
