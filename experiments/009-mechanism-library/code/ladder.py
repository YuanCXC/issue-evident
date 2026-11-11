# -*- coding: utf-8 -*-
"""文件层阶梯降级渲染（Rivet 的 Budget Shaping）。

为什么需要这个模块
------------------

现状（2026-11-11 实测，协议 §4.22）：文件层短名单对每个窗口文件只展开前
PER_FILE=10 个函数名，其余直接丢弃。实测代价：

    PER_FILE  函数级可点选   token
    10        129 / 262    234,610
    20        155          427,619
    60        181        1,013,196
    inf       191        1,940,904   (72.9%)

也就是说，62 个 gold 是被「丢弃」这个动作丢掉的，不是检索不到。

Rivet（arXiv:2610.34967）的 Budget Shaping 给的解法不是「多给预算」，
而是沿 fuller -> signature -> compact summary 的表示阶梯降级，而不是丢弃。
本模块实现这一点：同一个 token 预算下，把被丢弃的候选以更廉价的表示保住。

降级阶梯的三档
--------------

    name     纯限定名（最便宜）
    sig      签名 + 被调用者（S4_calls 同源，实测压缩到 13.8%）
    summary  签名 + 首条 docstring
    full     完整正文

不变量
------

1. 本模块只改渲染，不改候选集合、不改顺序、不改检索分数。
   因此它不会与 §4.22 的读序缺陷、也不会与 S4_calls 的收益互相干扰。
2. 每一档的 token 成本是实测比例，不是估计：见 COST_RATIO。
3. 渲染结果可确定性复现，不含随机性。
"""
from __future__ import annotations

import re


COST_RATIO = {
    "name": 0.05,
    "sig": 0.138,
    "summary": 0.30,
    "full": 1.0,
}

NL = chr(10)


def tier_for(index_in_file, tiers):
    """按文件内序号决定该函数用哪一档表示。"""
    acc = 0
    for name, cap in tiers:
        acc += cap
        if index_in_file < acc:
            return name
    return tiers[-1][0]


_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)", re.M)
_CALL_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")

def _strip_defaults(params):
    """去掉参数默认值，只留参数名，进一步省 token。"""
    out = []
    for p in params.split(","):
        p = p.strip()
        if not p:
            continue
        out.append(p.split("=")[0].strip())
    return ", ".join(out)


def _first_doc_line(body):
    """取函数体里的第一条 docstring 行（如果有）。"""
    m = re.search('"""([^"]{1,200})', body) or re.search("'''([^']{1,200})", body)
    if not m:
        return ""
    line = m.group(1).strip().splitlines()[0].strip()
    return line


def summarize_body(text, max_calls=3):
    """从函数体正文压出一句签名式摘要：签名 + 前几个被调用者。

    这是 sig 档的兜底实现。真正接入时应复用已有骨架方案
    （scripts/2026-11-11-m8-skeleton-matrix.py 里的 S4_calls），
    本模块为可独立测试，提供这个轻量实现。
    """
    if not text:
        return ""
    m = _DEF_RE.search(text)
    name = m.group(1) if m else None
    sig = ("%s(%s)" % (name, _strip_defaults(m.group(2)))) if m else ""
    calls = []
    for c in _CALL_RE.findall(text):
        if c != name and c not in calls:
            calls.append(c)
        if len(calls) >= max_calls:
            break
    if sig and calls:
        return "%s -> %s" % (sig, ", ".join(calls))
    return sig or ("-> " + ", ".join(calls) if calls else "")

def render_shortlist_ladder(byf, tiers, bodies=None, max_chars=None):
    """把按文件分组、已排好序的候选渲染成阶梯表示的短名单。

    参数
    ----
    byf : dict[str, list[dict]]
        {文件路径: [候选, ...]}，每个候选至少含 qname；若含 start/end
        且给了 bodies，则可以取到函数体做 sig/summary 档。
    tiers : list[(档名, 数量)]
        文件内序号 -> 档。例如 [("full", 10), ("sig", 10), ("summary", 10**9)]。
    bodies : dict[(path, qname), str] | None
        函数体正文。缺失时 sig/summary 档退化为 name 档。
    max_chars : int | None
        单个 full 档正文的字符上限。None 表示不截断。

    返回
    ----
    (text, stats)
        text  渲染后的短名单文本
        stats {"by_tier": {...}, "cost": float, "n_candidates": int}
    """
    bodies = bodies or {}
    lines = []
    by_tier = {}
    cost = 0.0
    n_cand = 0

    for path in sorted(byf):
        cands = byf[path]
        names_only = []
        detail = []
        for i, f in enumerate(cands):
            tier = tier_for(i, tiers)
            qname = f.get("qname") or f.get("name") or "?"
            body = bodies.get((path, qname)) or f.get("text") or ""
            if tier == "name":
                names_only.append(qname)
            elif tier == "sig":
                detail.append("  - " + (summarize_body(body) or qname))
            elif tier == "summary":
                piece = summarize_body(body) or qname
                doc = _first_doc_line(body)
                if doc:
                    piece = "%s  # %s" % (piece, doc)
                detail.append("  - " + piece)
            else:
                piece = body.strip() or qname
                if max_chars is not None:
                    piece = piece[:max_chars]
                detail.append("  " + piece)
            by_tier[tier] = by_tier.get(tier, 0) + 1
            cost += COST_RATIO.get(tier, 1.0)
            n_cand += 1

        head = path
        if names_only:
            head += "  [" + ", ".join(names_only) + "]"
        lines.append(head)
        lines.extend(detail)

    return NL.join(lines), {"by_tier": by_tier, "cost": cost, "n_candidates": n_cand}


def estimate_cost(tiers, n_per_file=10):
    """给 tiers 算「一个文件内 n_per_file 个候选」的相对总成本（相对全文=1.0）。

    与旧版的关键区别：分母是**实际候选数**，不是档位容量之和。
    旧版把最后的 10**9 当作真实容量，导致「其余全用最便宜档」被算成 0.05，
    那是错的口径——那个数字是「平均每个候选的成本」，不是「每个文件的成本」。
    """
    cost = 0.0
    for i in range(n_per_file):
        tier = tier_for(i, tiers)
        cost += COST_RATIO.get(tier, 1.0)
    return cost


if __name__ == "__main__":
    print("阶梯配置相对成本（每个候选，full=1.0）：")
    for name, t in [
        ("现状：10 全文，其余丢弃", [("full", 10)]),
        ("方案A：10 全文 + 10 签名 + 其余名", [("full", 10), ("sig", 10), ("name", 10**9)]),
        ("方案B：10 全文 + 10 签名 + 其余摘要", [("full", 10), ("sig", 10), ("summary", 10**9)]),
        ("方案C：10 全文 + 其余纯名", [("full", 10), ("name", 10**9)]),
    ]:
        print("  %-36s %.4f" % (name, estimate_cost(t)))