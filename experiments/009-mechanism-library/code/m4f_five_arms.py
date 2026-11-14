# -*- coding: utf-8 -*-
"""五臂等预算对照机制：A/B/C/D/E（用户 2026-11-14 授权实施）。

底座 = M4F（P1/F2 统一框架），固定 plan 跨臂复用。
唯一允许变化的变量 = 「第二次调用看到的源码集合 / 形态」。

臂定义（预注册，运行前冻结）：
  A 简单回填      M4F 现状：execute 顺序取前 max_bodies=5 个函数体、每函数 60 行
  B 按相关性装包  同预算、同调用，把函数体按与编辑假设词面重合重排后取前 5
  C 扩大上下文    同总预算下放宽：max_bodies=5 → 8、body_max_lines=60 → 40（总行数近似）
  D M4Fsig        同序同数、只把函数体换成签名（既有消融，隔离源码内容净贡献）
  E 拟改造规则    按行为解释分歧成组选择关联证据（本次唯一新增机制）

E 臂规则（可执行、不引入新模型调用、不预看 gold）：
  1. 以规划起始符号为锚，用 P1 结构关系构造关联组：
     同类兄弟(containment.siblings) / import 关联文件(importers_of, imports_of)
  2. 组内按「与编辑假设的行为解释分歧」排序：符号名与假设词面重合但
     角色不同（入口 vs 内部实现）优先；同文件内多符号成组，避免只见入口
  3. 在 A 臂完全相同的预算（5 个函数、每个 60 行）内，用成组选择替代原序前 5
  4. 与 A/B/C/D 共用同一 judge() 提示、max_tokens、调用次数、最终排序规则

数据限制（如实标注）：P1 无 call 边、无符号引用边，关联组只能用
containment / import 两路，故 E 臂仍为 F2 机制适配，非忠实复现。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m4f_curaloc_body import M4FPlanner
from mechanism import register


def _toks(s):
    return set(re.findall(r"[a-z_][a-z0-9_]*", (s or "").lower()))


def _base_order(planner, plan, cands):
    """A 臂原序：起始符号优先 + execute 顺序。"""
    start = plan.get("start")
    order = []
    if start:
        order.append(start)
    for f in cands:
        if start and (f["path"], f["qname"]) == (start["path"], start["qname"]):
            continue
        order.append(f)
    return order


def _read_bodies(planner, world, funcs):
    """按臂预算读函数体，返回 [{func, body}]。"""
    cap = planner.params["body_max_lines"]
    out = []
    for f in funcs:
        body = world.read_function(f, max_lines=cap)
        if body:
            out.append({"func": f, "body": body})
    return out


class ArmPlanner(M4FPlanner):
    """五臂共用基类：只替换 read_evidence，其余全部继承 M4F。"""

    arm = "A"

    def __init__(self):
        super().__init__()
        self.mid = "M4F-" + self.arm
        self.name = "M4F 等预算对照臂 " + self.arm
        self.note = "仅替换第二次调用看到的证据集合/形态；其余与 M4F 完全一致"

    # 子类覆写：返回 [{func, body}]
    def select_evidence(self, world, plan, cands):
        raise NotImplementedError

    def read_evidence(self, world, plan, cands):
        # 纯观察：记录 S2 候选集合供三类覆盖测量，不参与任何决策
        self.last_cands = list(cands)
        return self.select_evidence(world, plan, cands)


# ---------------------------------------------------------------- A
@register
class M4FA(ArmPlanner):
    arm = "A"

    def __init__(self):
        super().__init__()
        self.note = "简单回填：execute 原序取前 5 个函数体（基线）"

    def select_evidence(self, world, plan, cands):
        order = _base_order(self, plan, cands)[: self.params["max_bodies"]]
        return _read_bodies(self, world, order)


# ---------------------------------------------------------------- B
@register
class M4FB(ArmPlanner):
    arm = "B"

    def __init__(self):
        super().__init__()
        self.note = "按相关性装包：同预算，函数体按编辑假设词面重合重排后取前 5"

    def select_evidence(self, world, plan, cands):
        hyp = _toks(plan.get("hypothesis") or "")
        order = _base_order(self, plan, cands)
        scored = []
        for i, f in enumerate(order):
            ov = len(hyp & _toks(f.get("qname") or ""))
            scored.append((-ov, i, f))
        scored.sort(key=lambda x: (x[0], x[1]))
        return _read_bodies(self, world, [f for _, _, f in scored[: self.params["max_bodies"]]])


# ---------------------------------------------------------------- C
@register
class M4FC(ArmPlanner):
    arm = "C"

    def __init__(self):
        super().__init__()
        self.note = "扩大上下文：同总行数预算，5x60 行改为 8x40 行"
        self.params = dict(self.params)
        self.params["max_bodies"] = 8
        self.params["body_max_lines"] = 40

    def select_evidence(self, world, plan, cands):
        order = _base_order(self, plan, cands)[: self.params["max_bodies"]]
        return _read_bodies(self, world, order)


# ---------------------------------------------------------------- D
@register
class M4FD(ArmPlanner):
    arm = "D"

    def __init__(self):
        super().__init__()
        self.note = "M4Fsig：同序同数，只把函数体换成签名（隔离源码内容净贡献）"

    def select_evidence(self, world, plan, cands):
        out = []
        for f in _base_order(self, plan, cands)[: self.params["max_bodies"]]:
            sig = world.signature_of(f)
            if sig:
                out.append({"func": f, "body": sig})
        return out


# ---------------------------------------------------------------- E
@register
class M4FE(ArmPlanner):
    """拟改造规则：按行为解释分歧成组选择关联证据。

    不引入新模型调用、不预看 gold。只用 P1 的 containment / imports_of /
    importers_of / by_file / read_function。
    """
    arm = "E"

    def __init__(self):
        super().__init__()
        self.note = ("关联证据成组选择：以起始符号为锚，用同类兄弟与 import 关联",
                     "构造组，按行为解释分歧排序，等预算取前 5 个函数体")
        self.last_groups = None

    def _related(self, world, start, cands):
        """构造「锚 + 结构关联」分组。返回 [(func, group_id, role)]。"""
        start_key = (start["path"], start["qname"]) if start else None
        groups = {}   # group_id -> list of (func, role)
        seen = set()

        def add(f, gid, role):
            # S3 = 选哪些源码送入第二次调用，允许取 S2 候选集之外的结构邻居；
            # 这正是「关联证据成组」与「简单回填」的区别。S2 覆盖单独测，不混。
            if not f:
                return
            k = (f["path"], f["qname"])
            if k in seen:
                return
            seen.add(k)
            groups.setdefault(gid, []).append((f, role))

        # 组 0：锚本身（入口）
        if start:
            add(start, "anchor", "entry")

        # 组 1：同类兄弟（同文件/同类内部实现）—— containment 的 siblings
        if start:
            try:
                cont = world.containment(start) or {}
                for s in (cont.get("siblings") or [])[: self.params.get("t_expand", 3)]:
                    f = world.function(s["path"], s["qname"])
                    add(f, "siblings", "internal")
            except Exception:
                pass

        # 组 2：import 关联文件里的函数（文件级，无 call 边）
        # 注意 importers_of 的参数是 module 名而非文件路径，且扫全库成本极高；
        # 这里只用正向 imports_of（参数确为 path），避免误用与账本爆炸。
        if start:
            try:
                for m in (world.imports_of(start["path"]) or [])[:2]:
                    guess = str(m).replace(".", "/") + ".py"
                    for p in world.paths:
                        if p.endswith(guess):
                            for f in world.by_file(p)[:2]:
                                add(f, "imports", "dependency")
                            break
            except Exception:
                pass

        # 组 3：其余候选按 execute 原序兜底（保证等预算凑满）
        for f in cands:
            k = (f["path"], f["qname"])
            if k != start_key:
                add(f, "fallback", "other")
        return groups

    def select_evidence(self, world, plan, cands):
        hyp = _toks(plan.get("hypothesis") or "")
        start = plan.get("start")
        groups = self._related(world, start, cands)
        self.last_groups = {g: [(f["path"], f["qname"], r) for f, r in items]
                            for g, items in groups.items()}

        # 组内按「与假设的行为解释分歧」排序：
        #   词面重合但角色不同（entry/internal/dependency/dependent）优先，
        #   让第二次调用同时看到入口差异与内部实现，而非重复公共上下文。
        scored = []
        for gid, items in groups.items():
            for seq, (f, role) in enumerate(items):
                ov = len(hyp & _toks(f.get("qname") or ""))
                # 先按组（成组），组内按 (角色差异, 词面重合, 原序)
                role_rank = {"entry": 0, "internal": 1, "dependency": 2,
                             "dependent": 3, "other": 4}.get(role, 9)
                scored.append((gid != "fallback", role_rank, -ov, seq, f))
        # 成组：非兜底组在前；同组内保持角色与重合序
        scored.sort(key=lambda x: (not x[0], x[1], x[2], x[3]))

        selected, seen = [], set()
        for _, _, _, _, f in scored:
            k = (f["path"], f["qname"])
            if k in seen:
                continue
            seen.add(k)
            selected.append(f)
            if len(selected) >= self.params["max_bodies"]:
                break
        return _read_bodies(self, world, selected)
