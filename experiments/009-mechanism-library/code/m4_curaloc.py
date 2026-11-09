"""M4：CuraLoc —— 编辑假设驱动的检查规划（P1 档）。

论文依据（`docs/design/2026-11-07-文献档案.md` L98–L103）
------------------------------------------------------
「用**紧凑的行为与结构描述**表示候选文件中的符号（不发原始源码）；
**单次规划决策**联合选择：起始符号 + 要走的代码关系 + **关于可能编辑的假设**；
之后**确定性检索**执行」

核心操作拆解（见 `docs/archive/2026-11-09-机制核心操作清单.md`）
------------------------------------------------------------
1. 紧凑描述  用行为+结构描述代替原始源码送入规划（省 token）
2. 单次规划  一次决策同时产出三样东西：起始符号 / 代码关系 / 编辑假设
3. 确定性执行 规划之后按选定关系机械地展开，不再调用模型

**三者缺一即不是「检查规划」**：只留「起始符号」就是选一个入口，机制名里的
「规划」二字被拿掉；只留「假设」而不驱动关系，假设就无处施力。

本实现保留了什么、丢掉了什么（预注册，必须如实写在 info 里）
----------------------------------------------------------
kept:
  · 单次规划联合决策（三样东西一次产出）
  · 确定性检索执行（规划后不再调模型）
  · 紧凑描述层（行为与结构描述，不发原始源码）
dropped:
  · 论文原生的三视角 S1 文件排序（档案 L102 提到「三视角投票」，未给具体权重）
  · **调用关系**：库中无任何调用边（见 `p1_access.py` 的 NOT_AVAILABLE），
    故「要走的代码关系」只能用**包含关系 + import 关系**两路，缺 call 一路
  · 论文的 F=10 / T=3 预算调参曲线（档案 L103 未给具体取值表）

因此本机制定级 **F2（机制适配）**，不是忠实复现。即使运行在 P1 档也一样：
缺调用边是**数据限制**，不是实现取舍。

实现结构
--------
`plan()`   一次 LLM 调用 → 起始符号 + 关系类型 + 编辑假设
`execute()` 按关系确定性展开 → 候选序列
`rank()`   用假设与候选的描述做确定性打分

规划失败时（解析不出合法计划）退回 M0 行为，并在成本账本里记为一次调用。
**不允许静默退回**——退出必须可观测，否则「机制无效」与「模型没按格式输出」
会混为一谈。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p1_mechanism import P1Mechanism
from mechanism import register

# 关系类型：论文要求的是「要走的代码关系」。P1 只有其中两路。
REL_CONTAIN = "contain"      # 类 ↔ 方法（包含关系）
REL_IMPORT = "import"        # 文件 → 被 import 的模块
REL_NONE = "none"

REL_NAMES = {
    REL_CONTAIN: "包含关系（类—方法）",
    REL_IMPORT: "import 关系（文件—模块）",
    REL_NONE: "不走关系（仅按起始符号）",
}


def _compact_symbol(world, f, max_chars=220):
    """紧凑的行为与结构描述。**不发原始源码**，这是论文的核心选择。

    结构部分：路径、符号名、行跨度、文件内名次、所属类。
    行为部分：签名（截断）。
    两者合起来控制在 ~220 字符，使 10 个符号只占 ~2K token。
    """
    cls = world.containment(f)["class"]
    sig = world.signature_of(f) or ""
    sig = " ".join(sig.split())[:110]
    parts = [
        f"path={f['path']}",
        f"symbol={f.get('qname')}",
        f"lines={f.get('start')}-{f.get('end')}",
        f"in_file_rank={f.get('in_file_rank')}",
    ]
    if cls:
        parts.append(f"class={cls['qname']}")
    if sig:
        parts.append(f"sig={sig}")
    s = " | ".join(parts)
    return s[:max_chars]


class CuraLocPlanner(P1Mechanism):
    def __init__(self):
        super().__init__(
            mid="M4",
            name="编辑假设驱动的检查规划",
            paper="CuraLoc",
            stage="S4",
            calls="generative",
            note="单次规划联合选择起始符号+关系+编辑假设，之后确定性执行",
            params={"f_files": 10, "t_expand": 3, "max_window": 120},
        )

    # ---------------------------------------------------------- 规划
    def plan(self, world, q_terms, text, cand_files):
        """一次 LLM 调用产出：起始符号 + 关系类型 + 编辑假设。

        `cand_files`：前 F 个候选文件（论文的 F=10）。
        送入的是**紧凑描述**，不是源码。
        """
        from llm import call_json

        desc = []
        idx = {}
        n = 0
        for path in cand_files:
            funcs = world.by_file(path)[:3]
            for f in funcs:
                n += 1
                key = f"S{n}"
                idx[key] = f
                desc.append(f"[{key}] {_compact_symbol(world, f)}")

        prompt = (
            "你是仓库级缺陷定位的规划器。根据 issue 与候选符号描述，做出**一次**"
            "规划决策，同时给出三样东西：\n"
            "1. start_symbol：最可能包含缺陷的起始符号编号（如 S3）\n"
            "2. relation：从该起始符号继续检查时应走的代码关系，"
            "只能是 contain / import / none 之一\n"
            "3. edit_hypothesis：一句话描述「可能的修改」，即代码需要被改成什么\n\n"
            "只输出 JSON："
            '{"start_symbol":"S3","relation":"contain","edit_hypothesis":"..."}\n\n'
            f"## issue\n{text[:3000]}\n\n"
            f"## 候选符号（紧凑描述）\n" + "\n".join(desc)
        )
        obj, usage = call_json(prompt, max_tokens=400)
        wd = world.ledger
        wd.add(gen_calls=1,
               gen_prompt_tokens=usage.get("prompt_tokens", 0),
               gen_output_tokens=usage.get("completion_tokens", 0))

        if not obj:
            return None, {}
        start = str(obj.get("start_symbol") or "").strip()
        rel = str(obj.get("relation") or "").strip().lower()
        hyp = str(obj.get("edit_hypothesis") or "").strip()
        if rel not in (REL_CONTAIN, REL_IMPORT, REL_NONE):
            rel = REL_NONE
        if not hyp:
            return None, {}
        return {"start": idx.get(start), "start_key": start,
                "relation": rel, "hypothesis": hyp}, idx

    # ---------------------------------------------------------- 确定性执行
    def execute(self, world, plan, idx, budget=10):
        """按规划选定的关系**机械展开**，不再调用模型。

        展开顺序即论文的「确定性检索执行」：
          起始符号 → 沿 relation 取邻居 → 其余候选按原序兜底
        """
        out, seen = [], set()

        def push(f):
            if not f:
                return False
            k = (f["path"], f["qname"])
            if k in seen:
                return False
            seen.add(k)
            out.append(f)
            return True

        start = plan.get("start")
        push(start)

        rel = plan.get("relation")
        if rel == REL_CONTAIN and start:
            c = world.containment(start)
            # 同类兄弟：这是「走包含关系」的实际含义
            for s in c["siblings"][: self.params["t_expand"]]:
                f = world.function(s["path"], s["qname"])
                if f:
                    push(f)
        elif rel == REL_IMPORT and start:
            mods = world.imports_of(start["path"])
            for m in mods[: self.params["t_expand"]]:
                # import 关系的落点：该模块对应文件里的函数
                guess = m.replace(".", "/") + ".py"
                for p in world.paths:
                    if p.endswith(guess):
                        for f in world.by_file(p)[:2]:
                            push(f)
                        break

        # 兜底：候选按池内原序补齐
        for f in idx.values():
            if len(out) >= budget:
                break
            push(f)
        if len(out) < budget:
            for f in world.all_functions():
                if len(out) >= budget:
                    break
                push(f)
        return out[:budget]

    # ---------------------------------------------------------- 排序
    def rank(self, world, plan, cands, budget=10):
        """用编辑假设与候选描述做**确定性**打分，产出最终 top-10。

        打分只用词面重合与结构先验，不调模型——这是「确定性执行」的一部分。
        """
        hyp = (plan.get("hypothesis") or "").lower()
        htok = set(re.findall(r"[a-z_][a-z0-9_]*", hyp))
        start = plan.get("start")

        def score(f):
            name_toks = set(re.findall(
                r"[a-z_][a-z0-9_]*", (f.get("qname") or "").lower()))
            ov = len(htok & name_toks)
            # 起始符号优先；同类兄弟次之；其余按假设重合
            is_start = 1 if (start and f["path"] == start["path"]
                             and f["qname"] == start["qname"]) else 0
            return (-is_start, -ov, f.get("s0_rank", 10 ** 9))

        return sorted(cands, key=score)[:budget]

    # ---------------------------------------------------------- 主入口
    def run_world(self, world, q_terms, text, budget=10):
        allf = world.all_functions()
        if not allf:
            return []

        # 候选文件：按全仓函数序取前 F 个不同文件（F=10）
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= self.params["f_files"]:
                break

        plan, idx = self.plan(world, q_terms, text, files)
        if not plan:
            # 规划失败：退回 M0 行为，但**不静默**——成本账本已记一次调用，
            # 且 self.last_plan_ok 置 False 供 runner 统计失败率。
            self.last_plan_ok = False
            self.last_plan = None
            return [(f["path"], f["qname"]) for f in allf[:budget]]

        self.last_plan_ok = True
        self.last_plan = plan
        cands = self.execute(world, plan, idx, budget=max(budget * 2, 20))
        ranked = self.rank(world, plan, cands, budget=budget)
        return [(f["path"], f["qname"]) for f in ranked]


@register
class M4(CuraLocPlanner):
    pass
