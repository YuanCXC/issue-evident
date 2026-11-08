"""M3：RepoNav —— 文件内符号组织与候选可见性（零调用）。

复现的是**阶段③（候选组织）**，不是 RepoNav 整个 agent。
RepoNav 的核心观察：`Correct File, Wrong Function` 占函数级 miss 44–58%，
根因是"过早锚定"——系统一旦在某文件取了几个函数，就不再回看同文件的其余符号。
它的做法是**不改检索分数**，只改候选的组织方式与可见性。

本模块实现该阶段的两个可独立开关的组织规则：

  grouped   同一文件的函数在输出中连续排列（而非按全局分散）
            作用：让"整文件可见"，避免同文件的正确函数被别处挤掉
  diversity 当某文件已占名额时，限制再给它的名额（避免单文件垄断）

两者都必须**不使用新分数**，只用池里已有的 `s0_rank` 与 `path`，
否则就不再是「组织」而是「重排」，会与 005/FF 系列混淆。
"""
from __future__ import annotations

from mechanism import Mechanism, register


class RepoNavOrganizer(Mechanism):
    def __init__(self):
        super().__init__(
            mid="M3",
            name="文件内符号组织与候选可见性",
            paper="RepoNav",
            stage="S3",
            calls="none",
            note="不改检索分数，只改候选组织与可见性",
            params={"grouped": True, "per_file_cap": 0},
        )

    def run(self, pool, q_terms, text, budget=10, grouped=True, per_file_cap=0):
        """pool: 冻结池（已按 s0_rank 排序）。返回 [(path, qname), ...]。"""
        cands = list(pool)          # 池内候选，保持原序
        if grouped:
            # 文件内聚：按「该文件在池中首次出现的名次」排文件，再按池内序排文件内函数
            first = {}
            for i, c in enumerate(cands):
                first.setdefault(c["path"], i)
            order = sorted(range(len(cands)),
                           key=lambda i: (first[cands[i]["path"]], cands[i]["s0_rank"]))
        else:
            order = list(range(len(cands)))

        cap = per_file_cap
        used = {}
        out = []
        if cap > 0:
            # 第一轮：每文件最多 cap 个
            for i in order:
                c = cands[i]
                if used.get(c["path"], 0) >= cap:
                    continue
                out.append(c)
                used[c["path"]] = used.get(c["path"], 0) + 1
                if len(out) >= budget:
                    break
            # 未填满则放宽（diversity 只在有竞争时生效）
            if len(out) < budget:
                for i in order:
                    c = cands[i]
                    if c in out:
                        continue
                    out.append(c)
                    if len(out) >= budget:
                        break
        else:
            out = [cands[i] for i in order[:budget]]

        return [(c["path"], c["qname"]) for c in out[:budget]]


@register
class M3(RepoNavOrganizer):
    pass
