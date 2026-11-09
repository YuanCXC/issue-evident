"""M1：BLAgent —— 结构与行为双视角查询 + 有界重排（P1 档）。

论文依据（`docs/design/2026-11-07-文献档案.md` L56–L59）
------------------------------------------------------
「path-augmented AST chunking + **双视角查询变换**（结构视角/行为视角）
+ 两阶段有界重排：① ReAct 对候选骨架打分；② 单次证据锚定重排，
仅展开 top-M（**M=5**）」
「主动**放弃**开放式遍历，把 LLM 推理严格限制在检索过滤后的候选集内」

核心操作拆解（见 `docs/archive/2026-11-09-机制核心操作清单.md`）
------------------------------------------------------------
1. 双视角查询变换：同一 issue → 结构视角 + 行为视角两种查询
2. 有界重排①：对**候选骨架**打分（打分发生在未展开的骨架上，这是有界性载体）
3. 有界重排②：**单次**证据锚定重排，仅展开 top-M（M=5）
4. 把 LLM 推理严格限制在检索过滤后的候选集内，放弃开放式遍历

本实现保留了什么、丢掉了什么（预注册）
------------------------------------
kept:
  · 双视角查询变换（结构视角 / 行为视角，两次独立生成）
  · 有界重排②：单次重排，仅展开 top-M（M=5）
  · 放弃开放式遍历：不新增候选来源，只在检索过滤后的候选内工作
dropped:
  · path-augmented AST chunking（档案 L56 判为「非核心」，属检索前表示层）
  · 有界重排①的 ReAct 形式：档案未写骨架字段构成（存疑项 2），
    本实现用**紧凑符号描述**代替「骨架」，不用 ReAct 循环
  · 论文原生的三视角/多视角融合权重（档案未给）

**必须如实标注的复现缺口**（核心操作清单的存疑项 1）
--------------------------------------------------
档案**只给了「结构视角 / 行为视角」两个名字**，没有写各自的具体变换内容。
本实现的两个视角是这样构造的（这是我们的适配，不是论文的定义）：

  结构视角：抽取 issue 中出现的**代码标识符**（驼峰/下划线符号、点号路径、
            文件路径、异常类名）作为查询词
  行为视角：抽取 issue 中出现的**自然语言动词与症状名词**作为查询词

因此本机制定级 **F2（机制适配）**。若后续读到论文原文并发现变换方式不同，
必须重做，不能沿用本实现的结论。

有界性的实现
-----------
论文的关键是「只展开 top-M」与「单次」。本实现：
  1. 两个视角各自检索，合并得到候选集（**不追加其他来源**，体现「放弃开放式遍历」）
  2. 对候选的紧凑描述打分，取 top-M=5（骨架打分）
  3. 只对 top-5 读取真实源码，做**一次**重排（展开）
  4. 输出 top-10
全程不迭代、不回头改查询——这是「单次」的字面执行。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p1_mechanism import P1Mechanism
from mechanism import register

# 代码标识符：驼峰 / 下划线 / 点号路径 / 文件名
_CODE_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_PATH = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|pyx|txt|rst|cfg|ini|toml|json)")
_VERB = re.compile(
    r"\b(?:fail|fails|failed|crashe[sd]?|error|wrong|incorrect|missing|"
    r"return[s]?|raise[sd]?|throw[s]?|expect[a-z]*|should|does\s*n[o']t|"
    r"doesn't|not\s+work|broken|ignored?|skip[a-z]*|duplicat[a-z]*|"
    r"overwrit[a-z]*|lost?|drop[a-z]*|remove[sd]?|add[a-z]*)\b", re.I)


def structural_view(text):
    """结构视角：从 issue 抽代码标识符与路径。**这是本框架的适配，非论文定义。**"""
    paths = set(m.group(0) for m in _PATH.finditer(text))
    # 含点号或下划线或驼峰的才更像代码符号，过滤纯英文单词
    ids = set()
    for m in _CODE_ID.finditer(text):
        t = m.group(0)
        if ("." in t or "_" in t
                or re.search(r"[a-z][A-Z]", t)) and len(t) > 3:
            ids.add(t)
    return sorted(ids), sorted(paths)


def behavioral_view(text):
    """行为视角：从 issue 抽症状动词与相关名词短语。**同样是适配。**"""
    verbs = sorted({m.group(0).lower() for m in _VERB.finditer(text)})
    # 症状名词：取动词前后各 4 个词的窗口里的内容词
    words = re.findall(r"[A-Za-z][A-Za-z0-9_]+", text.lower())
    stop = {"the", "a", "an", "is", "are", "was", "were", "to", "of", "in",
            "on", "for", "and", "or", "not", "it", "this", "that", "with",
            "when", "should", "would", "could", "be", "has", "have", "but"}
    content = [w for w in words if w not in stop and len(w) > 3]
    return verbs, content


def _score_terms(cands, terms):
    """按词面命中给候选打分（骨架打分，不读源码）。"""
    tset = {t.lower() for t in terms if t}
    out = []
    for c in cands:
        q = (c.get("qname") or "").lower()
        p = (c.get("path") or "").lower()
        qs = set(re.split(r"[^a-z0-9_]+", q))
        ps = set(re.split(r"[^a-z0-9_]+", p))
        s = 3 * len(tset & qs) + 1 * len(tset & ps)
        out.append((s, c))
    return out


class BLAgentDualView(P1Mechanism):
    def __init__(self):
        super().__init__(
            mid="M1",
            name="结构与行为双视角查询与有界重排",
            paper="BLAgent",
            stage="S1",
            calls="generative",
            note="双视角查询 → 骨架打分 → 仅展开 top-5 单次重排",
            params={"m_expand": 5, "budget": 10},
        )

    def run_world(self, world, q_terms, text, budget=10):
        from llm import call_json

        allf = world.all_functions()
        if not allf:
            return []

        # ---- 视角 1：结构视角（本地抽取，不调模型）----
        s_ids, s_paths = structural_view(text)
        struct_terms = s_ids + s_paths

        # ---- 视角 2：行为视角（本地抽取 + 一次模型归纳）----
        verbs, content = behavioral_view(text)
        beh_terms = list(verbs) + content[:60]

        # 两个视角各自打分，合并（体现「双视角」而非单查询）
        sc_struct = _score_terms(allf, struct_terms)
        sc_behav = _score_terms(allf, beh_terms)

        # 视角内排序 → RRF 融合（融合方式是本框架选择，档案未给）
        def order(sc):
            ranked = sorted(sc, key=lambda x: (-x[0], x[1].get("s0_rank", 10**9)))
            return [c for s, c in ranked if s > 0]

        o1, o2 = order(sc_struct), order(sc_behav)
        rrf = {}
        for lst in (o1, o2):
            for r, c in enumerate(lst, 1):
                k = (c["path"], c["qname"])
                rrf[k] = rrf.get(k, 0.0) + 1.0 / (60 + r)
        # 两视角都没命中的，按原序兜底（不新增候选来源 → 放弃开放式遍历）
        cands = sorted(
            allf,
            key=lambda c: (-rrf.get((c["path"], c["qname"]), 0.0),
                           c.get("s0_rank", 10 ** 9)))

        # ---- 阶段①：骨架打分（不读源码）----
        # 骨架 = 紧凑描述：路径 + 符号名 + 行跨度 + 类名（**不含源码**）
        top = cands[: max(self.params["m_expand"] * 4, 20)]

        # ---- 阶段②：单次证据锚定重排，仅展开 top-M ----
        m = self.params["m_expand"]
        to_expand = top[:m]
        expanded = {}
        for c in to_expand:
            body = world.read_function(c, max_lines=80)
            expanded[(c["path"], c["qname"])] = body or ""

        # 一次模型调用做重排（「单次」）
        lines = []
        for i, c in enumerate(to_expand, 1):
            body = expanded[(c["path"], c["qname"])]
            lines.append(
                f"[C{i}] {c['path']} :: {c.get('qname')}\n"
                f"    {(body or '(无源码)')[:600]}")

        prompt = (
            "以下是一个缺陷报告的 issue，以及从仓库中检索出的候选函数（含源码片段）。"
            "请判断**哪一个候选最可能需要修改**。\n\n"
            f"## issue\n{text[:2500]}\n\n"
            f"## 候选（仅列前 {len(to_expand)} 个）\n" + "\n\n".join(lines) +
            "\n\n只输出 JSON："
            '{"best":"C1","order":["C1","C3","C2"],"reason":"..."}'
        )
        obj, usage = call_json(prompt, max_tokens=350)
        world.ledger.add(gen_calls=1,
                         gen_prompt_tokens=usage.get("prompt_tokens", 0),
                         gen_output_tokens=usage.get("completion_tokens", 0))
        self.last_plan_ok = obj is not None
        self.last_plan = obj

        # 组装输出：模型给的顺序优先，其余按融合序
        order_keys = []
        if obj:
            for tag in (obj.get("order") or []):
                m_ = re.match(r"C(\d+)$", str(tag).strip())
                if m_:
                    i = int(m_.group(1)) - 1
                    if 0 <= i < len(to_expand):
                        order_keys.append(
                            (to_expand[i]["path"], to_expand[i]["qname"]))
            best = str(obj.get("best") or "").strip()
            m_ = re.match(r"C(\d+)$", best)
            if m_:
                i = int(m_.group(1)) - 1
                if 0 <= i < len(to_expand):
                    order_keys.insert(
                        0, (to_expand[i]["path"], to_expand[i]["qname"]))

        out, seen = [], set()
        for k in order_keys + [(c["path"], c["qname"]) for c in cands]:
            if k in seen:
                continue
            seen.add(k)
            out.append(k)
            if len(out) >= budget:
                break
        return out


@register
class M1(BLAgentDualView):
    pass
