"""M4F 消融臂：只改「第 2 次调用看到什么」，其余与 M4F 完全一致。

为什么必须做这一臂（用户 2026-11-09 指定为最重要的一项）
-------------------------------------------------------
M4F 相对 M4 同时改变了三件事：加函数体、加一次模型调用、加一次重排机会。
若只比 M4 vs M4F，无法区分「源码内容的贡献」与「多一次思考的贡献」。

`M4Fsig` 与 M4F 的调用次数、提示结构、判断机制**完全相同**，只把证据从
函数体换成签名。两者之差即函数体内容的净贡献。

固定规划：两臂都用 `run_world_fixed_plan`（定义在 M4FPlanner 上），
plan 由外部传入，避免两臂从不同规划开始。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m4f_curaloc_body import M4FPlanner
from mechanism import register


class M4FsigPlanner(M4FPlanner):
    """第 2 次调用**只看签名**。与 M4F 唯一差别：证据形态。"""

    def __init__(self):
        super().__init__()
        self.mid = "M4Fsig"
        self.name = "规划式检查（仅签名，消融臂）"
        self.note = ("与 M4F 完全相同，但第 2 次调用只看到函数签名而非函数体；"
                     "用于隔离「源码内容的贡献」与「多一次思考的贡献」")

    def read_evidence(self, world, plan, cands):
        """与 M4F 同序同数，但取签名而非函数体。

        `max_bodies` 沿用 M4F 的取值，保证「看几个」这件事不变，
        唯一变化的是每个条目里放的是签名还是函数体。
        """
        sigs = []
        max_n = self.params["max_bodies"]
        start = plan.get("start")
        order = []
        if start:
            order.append(start)
        for f in cands:
            if start and (f["path"], f["qname"]) == (start["path"], start["qname"]):
                continue
            order.append(f)
        for f in order[:max_n]:
            sig = world.signature_of(f)
            if not sig:
                continue
            sigs.append({"func": f, "body": sig})
        return sigs


@register
class M4Fsig(M4FsigPlanner):
    pass
