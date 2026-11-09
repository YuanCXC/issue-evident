"""P1 档的机制基类与评测接入。

P0 机制的 `run(pool, q_terms, text, budget)` 只拿到 200 条元数据。P1 机制需要
更多：全仓候选、结构关系、源码内容。故 `P1Mechanism` 的接口是：

    run(world, q_terms, text, budget) -> [(path, qname), ...]

其中 `world` 是 `p1_access.P1World`，机制通过它取一切信息，并**必须**经过
它记账（`world.ledger`），否则成本无法统计。

为什么单独一个基类而不是改 `Mechanism`
--------------------------------------
`Mechanism.run` 的签名是 P0 的契约（只看 200 条元数据）。改它会破坏已有的
M0/M3/M5 与退化一致性测试。P1 机制是新契约，单独继承即可；两者共用
`STAGE_MAP` 的档位/忠实度声明。

**评测口径不变**：P1 与 P0 用同一 `evaluate.py`、同一 S1 主口径、同一 top-10
输出。变的只有信息权限，不是评价标准。这是「不同权限可比性」的前提——
若连指标定义都变，就无法判断差异来自权限还是来自评价。

退化一致性
----------
`P1World(enable=())` 时，本基类的机制会拿到与 P0 完全相同的输入（200 条元数据、
空源码、空结构）。这样同一个机制类可以在 P0/P1 两种权限下运行，
逐题对比即可确认「收益来自机制而非底座」。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mechanism import Mechanism, STAGE_MAP, TIER_NAMES, FIDELITY_NAMES


class P1Mechanism(Mechanism):
    """P1 机制的基类。子类实现 `run(world, q_terms, text, budget)`。"""

    tier = "P1"

    def run_world(self, world, q_terms, text, budget: int = 10):
        """子类必须实现。返回 [(path, qname), ...]。"""
        raise NotImplementedError

    # P0 接口不可用：防止把 P1 机制误当成 P0 机制接进旧 runner
    def run(self, pool, q_terms, text, budget: int = 10):
        raise RuntimeError(
            f"{self.mid} 是 P1 机制，需要 P1World，不能接 P0 的池接口。"
            f"请用 p1_runner.run_p1()。")

    def info_p1(self):
        d = self.info()
        d["tier_name"] = TIER_NAMES.get(d["tier"], "?")
        d["fidelity_name"] = FIDELITY_NAMES.get(d["fidelity"], "?")
        return d


def stage_info(mid: str) -> dict:
    return STAGE_MAP.get(mid, {})
