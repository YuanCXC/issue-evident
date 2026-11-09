"""M3：RepoNav —— 以文件为中心的导航脚手架（零调用）。

复现的是**阶段③（候选组织）**，不是 RepoNav 整个系统。

论文原文（档案 2026-11-07 文献档案 L243–245）
-------------------------------------------
「**后检索接口**：把扁平 snippet 重组为**以文件为中心的导航脚手架**，三块
`[ANCHORS]`（词法匹配入口符号，每文件 ≤2）、`[GLIMPSE]`（同文件内 3–5 个
**非锚点**符号）、`[CANDIDATE_TARGETS]`（≤4 条可行目标）。**不改检索分数**」

关键失败分析：*Correct File, Wrong Function* 占函数级 miss **44–58%**。

三块结构的对应实现
----------------
ANCHORS          文件内与 issue 词法匹配最强的符号，每文件 ≤2。
                 这是「该文件的入口」，告诉读者从这里进。
GLIMPSE          同文件内的**非锚点**符号 3–5 个，按池内名次。
                 作用：让读者看见「同文件的兄弟符号」，才能比较。
CANDIDATE_TARGETS 跨文件的可行目标 ≤4 条，取各文件 ANCHORS 的最优。

输出仍是 top-10 函数序列，但**排序方式**由这三块决定：
先出各文件的 ANCHORS（入口），再出被 ANCHORS 点亮的文件的 GLIMPSE（兄弟比较），
最后用 CANDIDATE_TARGETS 补齐。全程只用池内已有的 `score` / `s0_rank` /
`in_file_rank` / `q_terms` 词面重合，**不引入任何新检索分数**。

与「文件内聚」的区别
------------------
朴素的文件内聚（v1）只是把同文件函数排在一起；RepoNav 的结构在于
**区分入口符号与兄弟符号**，并按「入口 → 兄弟」的顺序组织，
这正是它声称能缓解 «同文件内语义相近函数无法区分» 的地方。
"""
from __future__ import annotations

from mechanism import Mechanism, register

try:
    from pool import tokenize_text
except Exception:  # 允许独立运行
    import re
    _ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

    def tokenize_text(t):
        return [x.lower() for x in _ID.findall(t or "")]


def _overlap(qset, c):
    """池内候选与 issue 的词面重合（只用已有信息，不造新分数）。"""
    toks = tokenize_text(c.get("qname") or "")
    return len(qset & set(toks))


class RepoNavScaffold(Mechanism):
    def __init__(self):
        super().__init__(
            mid="M3",
            name="以文件为中心的导航脚手架",
            paper="RepoNav",
            stage="S3",
            calls="none",
            note="ANCHORS + GLIMPSE + CANDIDATE_TARGETS，不改检索分数",
            params={"anchor_max": 2, "glimpse_min": 3, "glimpse_max": 5,
                    "target_max": 4},
        )

    def run(self, pool, q_terms, text, budget=10,
            anchor_max=2, glimpse_min=3, glimpse_max=5, target_max=4):
        cands = list(pool)
        if not cands:
            return []
        qset = set(q_terms or [])

        # ---- 按文件分组，保持池内名次 ----
        by_file = {}
        for c in cands:
            by_file.setdefault(c["path"], []).append(c)

        # ---- ANCHORS：每文件 ≤2，按 (词面重合, 池内名次) 取头部 ----
        anchors = {}
        for path, lst in by_file.items():
            ranked = sorted(lst, key=lambda c: (-_overlap(qset, c), c["s0_rank"]))
            anchors[path] = ranked[:anchor_max]

        # ---- GLIMPSE：同文件内的非锚点符号 ----
        glimpse = {}
        for path, lst in by_file.items():
            aset = {id(c) for c in anchors[path]}
            rest = [c for c in lst if id(c) not in aset]
            glimpse[path] = rest[:glimpse_max]

        # ---- CANDIDATE_TARGETS：跨文件 ≤4 条，取各文件锚点最优 ----
        per_file_best = []
        for path, anc in anchors.items():
            for i, c in enumerate(anc):
                per_file_best.append((i, -_overlap(qset, c), c["s0_rank"], c))
        per_file_best.sort()
        targets = [t[3] for t in per_file_best[:target_max]]

        # ---- 组织输出：三块**各自分配名额**，避免前一块独占 ----
        # v1 缺陷：先出 targets，再补 anchors，glimpse 永远轮不到，
        #          导致 glimpse_max 参数完全无效（实测跨度 0.00pp）。
        # 论文里 GLIMPSE 是脚手架的核心块之一，必须保证它有输出位。
        out, seen = [], set()

        def push(c):
            k = (c["path"], c["qname"])
            if k in seen:
                return False
            seen.add(k)
            out.append(c)
            return True

        # 名额切分：目标优先，但给兄弟符号留固定份额
        n_glimpse = min(glimpse_max, max(0, budget // 3)) if glimpse_max else 0
        n_target = min(target_max, budget - n_glimpse)
        n_anchor = budget - n_glimpse - n_target

        # 1) CANDIDATE_TARGETS
        for c in targets[:n_target]:
            push(c)
        # 2) ANCHORS（跨文件入口）
        for path in [c["path"] for c in targets]:
            for a in anchors.get(path, []):
                if len(out) >= n_target + n_anchor:
                    break
                push(a)
        for p in anchors:
            for a in anchors[p]:
                if len(out) >= n_target + n_anchor:
                    break
                push(a)
        # 3) GLIMPSE（同文件兄弟符号）
        if n_glimpse:
            for path in [c["path"] for c in targets] + list(anchors):
                for c in glimpse.get(path, []):
                    if len(out) >= n_target + n_anchor + n_glimpse:
                        break
                    push(c)
        # 4) 兜底：池内顺序补齐
        if len(out) < budget:
            for c in cands:
                if push(c) and len(out) >= budget:
                    break

        return [(c["path"], c["qname"]) for c in out[:budget]]


@register
class M3(RepoNavScaffold):
    pass
