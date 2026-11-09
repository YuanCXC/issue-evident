"""M4F：M4 的**真实源码检查**版本（独立实现，不覆盖 M4）。

为什么单独一个类而不是改 M4
==========================
用户 2026-11-09 裁定：保留原版 M4 与其结果，新增独立版本。理由：直接覆盖会让
此前的 40 题冒烟结果失去对应物，且无法做「同机制、仅差读函数体」的对照。

M4 的信息流缺陷（实测，见 §17.25）
---------------------------------
    1-plan    模型：issue + 紧凑描述（签名截断 110 字符，**无函数体**）
    2-execute 确定性：按关系展开候选
    3-rank    确定性：编辑假设词面重合 + s0_rank，**完全没有源码**

即：**没有「读到函数体后由模型再判断」这一步**。M4 的源码检查在本框架下未发生。

M4F 补什么、不补什么
-------------------
补（按用户「规划 → 读取 → 判断」接通）：
  R1 读取：只读**规划选中**的起始符号 + 其结构邻居的函数体（`read_function`），
     受 `max_bodies` 与逐函数行数上限约束。不改规划本身的输入。
  R2 判断：**第二次模型调用**，输入 = issue + 编辑假设 + 已读函数体（带编号），
     输出 = 修正后的候选排序（函数编号序列）+ 每个被读函数的判定（support /
     counter / unknown）+ 依据片段。这一步让函数体真正进入决策。

不补（用户明确暂缓，避免混淆归因）：
  · 不建独立的「支持/反证/未知」判定基础设施（那是 §17.25.6 的第 2 项）
  · 不做剪枝
  · 不改规划阶段的输入（避免把「多给了信息」与「改了提示词」混在一起）

忠实度：**仍为 F2**。读取函数体不是升级为忠实复现的充分条件（用户明确）。
另：本类新增了第二次模型调用，这是**本框架的扩展**，不是 CuraLoc 原文的一部分。
该扩展必须如实记入 `dropped` / `extensions`，不得冒充论文机制。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m4_curaloc import (CuraLocPlanner, REL_CONTAIN, REL_IMPORT, REL_NONE,
                        _compact_symbol)
from p1_mechanism import P1Mechanism
from mechanism import register


class M4FPlanner(CuraLocPlanner):
    """在 M4 的 plan/execute 之后，加入「读函数体 → 二次模型判断」两环。"""

    def __init__(self):
        super().__init__()
        self.mid = "M4F"
        self.name = "规划式检查（真实读取函数体）"
        self.params = dict(self.params)
        self.params.update({
            "max_bodies": 5,        # 二次判断时最多送几个函数体
            "body_max_lines": 60,   # 单个函数体最多读多少行
        })
        self.note = ("在 M4 基础上接通「读取函数体 → 二次模型判断」，"
                     "读取限于规划选中符号及其结构邻居")

    # ---------------------------------------------------------- R1 读取
    def read_evidence(self, world, plan, cands):
        """只读**规划选中**的起始符号及其结构邻居的函数体。

        为什么不是读全部候选：用户明确要求「只读取规划选中的函数」，
        避免第一次规划就吃进大量函数体、破坏原流程与词元预算。
        """
        bodies = []
        max_n = self.params["max_bodies"]
        cap = self.params["body_max_lines"]

        # 优先起始符号，其次按 execute 顺序
        start = plan.get("start")
        order = []
        if start:
            order.append(start)
        for f in cands:
            if start and (f["path"], f["qname"]) == (start["path"], start["qname"]):
                continue
            order.append(f)

        for f in order[:max_n]:
            body = world.read_function(f, max_lines=cap)
            if not body:
                continue
            bodies.append({"func": f, "body": body})
        return bodies

    # ---------------------------------------------------------- R2 判断
    def judge(self, world, plan, bodies, cands):
        """**第二次模型调用**：函数体进入决策。

        输入给模型的是真实函数体（带编号），让它：
          1. 对每个读过的函数给判定（support / counter / unknown）+ 依据
          2. 给出修正后的候选顺序

        返回 (order_keys, judgments, usage)。失败时返回 (None, None, usage)，
        **由调用方显式退回 M4 行为并记账**，不静默。
        """
        from llm import call_json

        if not bodies:
            return None, None, {}

        blocks = []
        for i, b in enumerate(bodies, 1):
            f = b["func"]
            blocks.append(
                f"[F{i}] path={f['path']} symbol={f['qname']} "
                f"lines={f['start']}-{f['end']}\n```python\n{b['body']}\n```")

        cand_lines = []
        cidx = {}
        for i, f in enumerate(cands, 1):
            key = f"C{i}"
            cidx[key] = f
            cand_lines.append(f"[{key}] {f['path']} :: {f['qname']}")

        prompt = (
            "你是仓库级缺陷定位的审查器。下面是 issue、一条编辑假设，"
            "以及若干**真实函数体**。请完成两件事：\n\n"
            "1. 对每个给出的函数体 F1..Fn，判断它与该编辑假设的关系：\n"
            "   support = 源码支持该假设在此处成立\n"
            "   counter = 源码**明确反驳**该假设在此处成立（必须指出具体依据）\n"
            "   unknown = 仅凭这段源码无法判断\n"
            "   判 counter 必须给出 evidence（源码原文摘录）。\n\n"
            "2. 给出你认为最可能包含缺陷的候选顺序（候选编号 C1..Cm 中选），"
            "可依据函数体内容，也可依据符号名。\n\n"
            "只输出 JSON：\n"
            '{"judgments":[{"f":"F1","verdict":"counter","evidence":"..."}],'
            '"order":["C3","C1","C7"]}\n\n'
            f"## issue\n{getattr(self, '_issue_text', '')[:3000]}\n\n"
            f"## 编辑假设\n{plan.get('hypothesis') or ''}\n\n"
            f"## 已读函数体\n" + "\n\n".join(blocks) + "\n\n"
            f"## 候选（供你排序）\n" + "\n".join(cand_lines)
        )

        obj, usage = call_json(prompt, max_tokens=900)
        wd = world.ledger
        wd.add(gen_calls=1,
               gen_prompt_tokens=usage.get("prompt_tokens", 0),
               gen_output_tokens=usage.get("completion_tokens", 0))

        if not obj:
            return None, None, usage

        # 把 F 编号映射回函数，供轨迹与后续核对
        fmap = {}
        for i, b in enumerate(bodies, 1):
            fmap[f"F{i}"] = b["func"]
        judgments = []
        for j in (obj.get("judgments") or []):
            if not isinstance(j, dict):
                continue
            key = str(j.get("f") or "").strip()
            verdict = str(j.get("verdict") or "").strip().lower()
            if verdict not in ("support", "counter", "unknown"):
                continue
            f = fmap.get(key)
            if not f:
                continue
            judgments.append({
                "func": f, "verdict": verdict,
                "evidence": str(j.get("evidence") or "").strip(),
            })

        order = []
        for c in (obj.get("order") or []):
            f = cidx.get(str(c).strip())
            if f and f not in order:
                order.append(f)
        if not order:
            return None, judgments or None, usage
        return order, judgments, usage

    # ---------------------------------------------------------- 固定规划入口
    def run_world_fixed_plan(self, world, q_terms, text, fixed_plan, budget=10):
        """用**外部传入的固定 plan** 跑，不重新调模型做规划。

        为什么需要：做 M4F-Body vs M4F-Signature 消融时，必须固定第一次规划的
        输出，否则两臂从不同规划开始，差异就混入了规划阶段的随机性。
        用户 2026-11-09 明确要求这一点。

        与 `run_world` 的唯一差别是 plan 的来源；后续 R1/R2 完全一致。
        """
        self._issue_text = text
        allf = world.all_functions()
        if not allf:
            return []

        start = fixed_plan.get("start")
        start_f = world.function(*start) if start else None
        if start_f is None:
            # 起始符号在本快照不存在：显式退回 M0 顺序，不静默
            self.last_plan_ok = False
            self.last_judge_ok = None
            self.last_judgments = None
            return [(f["path"], f["qname"]) for f in allf[:budget]]

        plan = {"start": start_f,
                "start_key": fixed_plan.get("start_key"),
                "relation": fixed_plan.get("relation"),
                "hypothesis": fixed_plan.get("hypothesis")}

        idx = {}
        n = 0
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= self.params["f_files"]:
                break
        for path in files:
            for f in world.by_file(path)[:3]:
                n += 1
                idx[f"S{n}"] = f

        self.last_plan_ok = True
        self.last_plan = plan

        cands = self.execute(world, plan, idx, budget=max(budget * 2, 20))
        bodies = self.read_evidence(world, plan, cands)
        order, judgments, usage = self.judge(world, plan, bodies, cands)
        self.last_judgments = judgments
        self.last_bodies = bodies

        if not order:
            self.last_judge_ok = False
            ranked = self.rank(world, plan, cands, budget=budget)
            return [(f["path"], f["qname"]) for f in ranked]

        self.last_judge_ok = True
        out, used = [], set()
        for f in order:
            k = (f["path"], f["qname"])
            if k not in used:
                used.add(k)
                out.append(f)
            if len(out) >= budget:
                break
        for f in self.rank(world, plan, cands, budget=budget):
            if len(out) >= budget:
                break
            k = (f["path"], f["qname"])
            if k not in used:
                used.add(k)
                out.append(f)
        return [(f["path"], f["qname"]) for f in out[:budget]]

    # ---------------------------------------------------------- 主入口
    def run_world(self, world, q_terms, text, budget=10):
        """规划 → 读取函数体 → 二次判断 → 输出。"""
        self._issue_text = text

        allf = world.all_functions()
        if not allf:
            return []

        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= self.params["f_files"]:
                break

        # 第 1 次模型调用：与原 M4 完全相同（不改规划输入）
        plan, idx = self.plan(world, q_terms, text, files)
        if not plan:
            self.last_plan_ok = False
            self.last_plan = None
            self.last_judge_ok = None
            self.last_judgments = None
            return [(f["path"], f["qname"]) for f in allf[:budget]]

        self.last_plan_ok = True
        self.last_plan = plan

        cands = self.execute(world, plan, idx, budget=max(budget * 2, 20))

        # R1：读函数体
        bodies = self.read_evidence(world, plan, cands)

        # R2：二次模型判断
        order, judgments, usage = self.judge(world, plan, bodies, cands)

        self.last_judgments = judgments
        self.last_bodies = bodies

        if not order:
            # 二次判断失败：**显式退回** M4 的确定性排序，不静默
            self.last_judge_ok = False
            ranked = self.rank(world, plan, cands, budget=budget)
            return [(f["path"], f["qname"]) for f in ranked]

        self.last_judge_ok = True
        # 模型给出的顺序在前，其余候选按原子序补齐，保证凑满 budget
        out, used = [], set()
        for f in order:
            k = (f["path"], f["qname"])
            if k not in used:
                used.add(k)
                out.append(f)
            if len(out) >= budget:
                break
        for f in self.rank(world, plan, cands, budget=budget):
            if len(out) >= budget:
                break
            k = (f["path"], f["qname"])
            if k not in used:
                used.add(k)
                out.append(f)
        return [(f["path"], f["qname"]) for f in out[:budget]]


@register
class M4F(M4FPlanner):
    pass
