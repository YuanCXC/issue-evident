"""S3 骨架零调用预筛：方向 14（数据流增强骨架）与方向 15（候选差异骨架）。

目的
----
在花真实模型调用之前，用**零调用**指标判断这两个 S3 表示方向是否值得进入真实
模型对照。**本脚本回答的是「该表示是否值得测」，不是「该表示有效」。**

复用口径（不得另起一套）
------------------------
全部复用 experiments/009-mechanism-library/code/ 与既有脚本的口径：
  · 题目：runs/early-probes/009-mechanism-library/bodies-cache.json（285 题，每題 6 个已读函数体）
  · 分词：pool.tokenize_text（BM25 同一实现）
  · 标识符：ID = [A-Za-z_][A-Za-z0-9_]{2,}
  · 基线表示：S4_calls，函数体逐字复制自 scripts/2026-11-11-m8-skeleton-matrix.py
  · 可用线索：未读 gold 裸名出现在表示文本里的比例（§4.16.2 定义）
  · 可判题集：短名单内含未读 gold 的题（114 题 / 129 gold，§4.16.3 B 臂口径）

**硬性自检**：本脚本重算的 S0_full / S4_calls 五项数字必须与
runs/early-probes/009-mechanism-library/skeleton-matrix.json **逐项相等**（token、压缩率、
标识符保留、稀有保留、可用线索）。不等就报错退出，不输出结论。

零调用与隔离
------------
本脚本**零模型调用**。gold 只在打分端读（算可用线索的分母、AUC 的标签），
**不参与任何表示构造**：S4_dflow 的输入只有函数体源码，候选差异骨架的输入
只有短名单里的候选体，两者都不接触 gold。

--------------------------------------------------------------------------------
预注册判据（运行前冻结，不得事后放宽）
--------------------------------------------------------------------------------

臂 A（方向 14 数据流增强骨架）
  表示：S4_calls + 调用点参数绑定（AST 取每个 Call 的实参，静态可定时记成
        「形参名/变量名 -> 被调函数」，并补回 S4_calls 丢弃的形参列表）。
  对照：S4_calls，**同题、同 K、同分词**。

  S3-1（两条同时成立才放行）：
    (i)  可用线索（未读 gold 裸名命中率）相对 S4_calls 提升 >= +1.0pp
    (ii) token 相对 S4_calls 增幅 <= +40%

  未达标 → 止损：方向 14 不进真实模型对照。

臂 B（方向 15 候选差异骨架）
  表示：每题窗口内前 K 个候选，两两算骨架词元交集/并集，把共有部分只写一次。
  对照：同一批候选的独立骨架（不去重）。

  S3-2（两条同时成立才放行）：
    (i)  token 节省 >= 20%
    (ii) 去重后 gold 与随机非 gold 的骨架距离可分性 AUC >= 0.60

  未达标 → 止损：方向 15 不进真实模型对照。

  **附加测（必须一起报）**：去重只改渲染、不改信息——每个候选的骨架词元集合
  在去重前后可精确重建（脚本会逐题验证并计数）。故「去重前后 AUC」按构造相同，
  那个比较本身给不出信息。去重唯一真实的用途是「同样预算装更多候选」，
  脚本因此额外报一项预算扩展测：去重后能多装多少候选、未读 gold 能被
  孤立度排进 top-10 的增益（按题配对，正负都报）。这一项不参与 S3-2 判据，
  但必须与判据结论并列报出，否则「止损」会漏掉唯一可能成立的那条路径。

任一不达标即如实报「止损」，**不换口径凑数**。

--------------------------------------------------------------------------------
本次冻结的常数（写死，不看结果调）
--------------------------------------------------------------------------------
  K_CAND            = 40    臂 B 的「窗口内前 K 个候选」
  ID                = [A-Za-z_][A-Za-z0-9_]{2,}
  RARE_THR_IDF      = 3.0   稀有标识符阈值（与 skeleton-matrix.py 同）
  AUC_SEED          = 20261112  随机非 gold 抽样的固定种子
  DELTA_CUE_PP      = 1.0
  MAX_TOKEN_GROWTH  = 40.0
  MIN_SAVING_PCT    = 20.0
  MIN_AUC           = 0.60

--------------------------------------------------------------------------------
三处必须写进任何引用本结果的口径说明
--------------------------------------------------------------------------------
1. **token 是 pool.tokenize_text 口径**，不是 BPE。活文档 §4.16.7 已实测该口径
   对代码段**系统性低估**。但因判据两侧用**同一个**分词器，比的是**比值**
   （增幅 / 节省率），比值对该低估不敏感。故「token 增幅 <= 40%」「节省 >= 20%」
   两条判据可用；**绝对 token 数不得当作 prompt 长度的实测值引用**。
2. **可用线索的基线本身很低**（S0_full 仅 6.1%，§4.16.3 已认定是真实上限低，
   不是构造拉平）。故 +1.0pp 门槛是**在低基线上**的相对提升，绝对量仍然很小。
3. **AUC 是可分性，不是可用性**。AUC 高只说明该距离能区分 gold 与非 gold，
   不说明把这个距离喂给模型就能提升定位——那需要真实模型对照。

用法
----
    python scripts/2026-11-12-m8-skeleton-probe.py
    python scripts/2026-11-12-m8-skeleton-probe.py --help
    python scripts/2026-11-12-m8-skeleton-probe.py --limit 20          # 冒烟
    python scripts/2026-11-12-m8-skeleton-probe.py --arm a             # 只跑臂 A
    python scripts/2026-11-12-m8-skeleton-probe.py --outdir scratch/smoke
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import random
import re
import sys
import textwrap
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E          # noqa: E402
import pool as P0             # noqa: E402
import p1_access as P1        # noqa: E402

BODIES_CACHE = ROOT / "runs/early-probes/009-mechanism-library/bodies-cache.json"
SKELETON_MATRIX = ROOT / "runs/early-probes/009-mechanism-library/skeleton-matrix.json"

# ---------------------------------------------------------------- 冻结常数
K_CAND = 40
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
RARE_THR_IDF = 3.0
AUC_SEED = 20261112

DELTA_CUE_PP = 1.0
MAX_TOKEN_GROWTH = 40.0
MIN_SAVING_PCT = 20.0
MIN_AUC = 0.60

BT = chr(96)


# ---------------------------------------------------------------- 复用实现
def s0_full(txt):
    return txt or ""


def s4_calls(txt):
    """签名 + 被调用者集合。**逐字复制自 m8-skeleton-matrix.py**。

    注意其「签名」实为 s.split("(")[0]，即 **def 名字行，形参列表被丢弃**。
    臂 A 正是要把这部分补回来 —— 这是本方向的信息来源之一。
    """
    names = []
    seen = set()
    for ln in (txt or "").splitlines():
        s = ln.strip()
        if s.startswith(("def ", "async def ", "class ")):
            names.append(s.split("(")[0].strip())
            continue
        for m in CALL.finditer(ln):
            n = m.group(1)
            if n not in seen and n not in ("if", "for", "while", "return", "print"):
                seen.add(n)
                names.append(n)
    return "\n".join(names)


def bare(qn):
    return qn.split(".")[-1]


def toks(txt):
    """统一分词口径：pool.tokenize_text。"""
    return P0.tokenize_text(txt or "")


def idf_of(bodies):
    """语料 IDF（与 skeleton-matrix.py 同式）。"""
    df = Counter()
    docs = 0
    for b in bodies:
        docs += 1
        for t in set(ID.findall(b.get("text") or "")):
            df[t] += 1
    return {t: math.log((docs + 1) / (c + 1)) + 1.0 for t, c in df.items()}


# ---------------------------------------------------------------- 臂 A 表示
def parse_body(text):
    """把函数体源码解析成 AST。返回 (tree, how) 或 (None, reason)。

    先 dedent 直接解析；失败再包一层 class（方法是缩进片段，且 def 内的
    self 参数需要合法上下文）；再失败则记 fail，**不猜**。
    """
    s = textwrap.dedent(text or "")
    if not s.strip():
        return None, "empty"
    try:
        return ast.parse(s), "plain"
    except SyntaxError:
        pass
    try:
        return ast.parse("class _W:\n" + textwrap.indent(s, "    ")), "wrapper"
    except SyntaxError as exc:
        return None, "syntax:%s" % exc.msg


def _arg_expr(node):
    """实参表达式 -> 静态可定的简短文本；定不了就退化成 unparse。"""
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def dflow_of(text, max_lines=None):
    """S4_calls + 参数绑定（方向 14 的表示）。

    输出两类信息，都来自 AST，**不看 gold**：
      1) 恢复形参列表：def name(p1, p2, *args, **kw)
      2) 调用点绑定：callee(param=var, pos2=var)  —— 即「形参名/变量名 -> 被调函数」
    max_lines=None 表示**不截断**（全部调用点都写出来）。这是主口径：
    截断值若由我自己定，判据就成了「我选的 max_lines」的函数，不是方向的性质。
    截断版本作为敏感性扫描单独报（见 --sweep-lines）。
    """
    base = s4_calls(text)
    tree, how = parse_body(text)
    if tree is None:
        # 解析失败：退回 S4_calls，并**显式标注**，不静默
        return base + "\n[ast:%s]" % how, {"ast": how, "n_calls": 0, "n_bind": 0}

    out = []
    fn = None
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = n
            break
    if fn is not None:
        a = fn.args
        params = [x.arg for x in (list(a.posonlyargs) + list(a.args))]
        if a.vararg:
            params.append("*" + a.vararg.arg)
        if a.kwarg:
            params.append("**" + a.kwarg.arg)
        for x in a.kwonlyargs:
            params.append(x.arg)
        if params:
            out.append("def %s(%s)" % (fn.name, ", ".join(params)))

    n_calls = n_bind = 0
    seen = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        n_calls += 1
        f = n.func
        callee = (f.attr if isinstance(f, ast.Attribute)
                  else (f.id if isinstance(f, ast.Name) else None))
        if not callee:
            continue
        binds = []
        for i, a in enumerate(n.args):
            if isinstance(a, ast.Name):
                binds.append("p%d=%s" % (i, a.id))
            elif isinstance(a, ast.Attribute):
                binds.append("p%d=%s" % (i, _arg_expr(a)))
        for kw in n.keywords:
            if kw.arg:
                binds.append("%s=%s" % (kw.arg, _arg_expr(kw.value)))
        if not binds:
            continue
        n_bind += 1
        line = "%s(%s)" % (callee, ", ".join(binds))
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
        if max_lines is not None and len(out) >= max_lines:
            break
    return "\n".join([base] + out), {"ast": how, "n_calls": n_calls,
                                     "n_bind": n_bind}


def param_names(text):
    """表示里出现的**参数名/变量名**集合（用于「参数名对未读 gold 的指向率」）。

    只取绑定里的形参名与传入的变量名，**不取被调函数名**——后者是 S4_calls
    已经提供的信号，算进来会重复计数、虚增指向率。
    """
    tree, _how = parse_body(text)
    if tree is None:
        return set()
    names = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        for kw in n.keywords:
            if kw.arg:
                names.add(kw.arg)
                if isinstance(kw.value, ast.Name):
                    names.add(kw.value.id)
        for a in n.args:
            if isinstance(a, ast.Name):
                names.add(a.id)
    return names


def unique_resolve(param, unread_bare_counts):
    """某个参数名能否**唯一解析**到未读 gold 候选。

    unread_bare_counts: {裸名: 该裸名对应的未读 gold 个数}（Counter）

    口径（严格，先冻结）：参数名与某个未读 gold 的裸名**完全相同**才算解析成功；
    若同名的未读 gold 多于一个，则视为歧义、不计入。
    这是下界——真实用途可能允许「参数名定位到所在文件/类」这类更宽的解析，
    但那需要额外假设，本轮不引入。
    """
    return unread_bare_counts.get(param, 0) == 1


# ---------------------------------------------------------------- 臂 B 表示
def skel_tokens(text):
    """候选体 -> 骨架词元集合。

    与 S4_calls 同源（签名名 + 被调用者名）再并上标识符集合，
    使「差异骨架」比对的确实是**词面骨架**而不是原文。**不看 gold。**
    """
    base = s4_calls(text)
    ids = set(ID.findall(text or ""))
    return set(ID.findall(base)) | ids


def jaccard(a, b):
    if not a and not b:
        return 0.0
    u = len(a | b)
    return (len(a & b) / u) if u else 0.0


def dedup_render(entries):
    """把 K 个候选的骨架渲染成「共有部分一次 + 各自差异」。

    entries: [(key, token_set), ...]，key = (path, qname)

    **只有出现在全部候选里的词元才能提到外面**。首版用了「>= 2 个候选」，
    那是有损的：只在 2 个候选里共有的词元会被写进公共段，于是第 3 个候选
    重建时会凭空多出这个词元。实测该口径下 0/82 题可精确重建，是构造错误，
    不是数据问题。改为「全部候选共有」后重建才是恒等的。
    """
    n = len(entries)
    df = Counter()
    for _k, ts in entries:
        for t in ts:
            df[t] += 1
    shared = {t for t, c in df.items() if c == n and n >= 2}
    lines = ["# shared(%d): %s" % (len(shared), " ".join(sorted(shared)))]
    for k, ts in entries:
        diff = ts - shared
        lines.append("%s::%s | %s" % (k[0], k[1], " ".join(sorted(diff))))
    return "\n".join(lines), shared


def plain_render(entries):
    """对照组：每个候选独立写全自己的骨架（不去重）。"""
    lines = []
    for k, ts in entries:
        lines.append("%s::%s | %s" % (k[0], k[1], " ".join(sorted(ts))))
    return "\n".join(lines)


def auc_of(pos, neg):
    """AUC = P(正样本距离 > 负样本距离)，用秩公式，O(n log n)。"""
    if not pos or not neg:
        return None
    allv = [(v, 1) for v in pos] + [(v, 0) for v in neg]
    allv.sort(key=lambda x: x[0])
    # 处理并列：给并列值相同平均秩
    ranks = [0.0] * len(allv)
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for t in range(i, j + 1):
            ranks[t] = avg
        i = j + 1
    r_pos = sum(r for r, (v, lab) in zip(ranks, allv) if lab == 1)
    n1, n0 = len(pos), len(neg)
    return (r_pos - n1 * (n1 + 1) / 2.0) / (n1 * n0)


# ---------------------------------------------------------------- 臂 A 计算
def run_arm_a(cache, gold, verbose=True):
    """方向 14：S4_calls vs S4_dflow，同题同 K 同分词。

    三个量：
      token 成本
      可用线索保留率（未读 gold 裸名在该表示里出现的比例）
      参数名对未读 gold 的指向率（新增指标）
    """
    tot = {"S4_calls": {"tok": 0, "cue": 0, "cue_den": 0},
           "S4_dflow": {"tok": 0, "cue": 0, "cue_den": 0}}
    ast_stat = Counter()
    ptr = {"representations": 0, "params_total": 0,
           "params_hit_unread": 0, "params_ambiguous": 0,
           "tasks_with_hit": 0, "tasks": 0}
    per_task = []
    skipped = []

    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unread = tgt - read
        unread_bare = {bare(q) for (_p, q) in unread}

        # bare -> 该裸名对应的未读 gold 个数（用于「唯一解析」判定）
        bare_count = Counter(bare(q) for (_p, q) in unread)
        unread_bare_set = set(unread_bare)

        t_calls = t_dflow = 0
        cue_calls = cue_dflow = 0
        task_hit = 0
        for b in rec["bodies"]:
            txt = b.get("text") or ""
            a = s4_calls(txt)
            bb, info = dflow_of(txt)
            ast_stat[info["ast"]] += 1
            t_calls += len(toks(a))
            t_dflow += len(toks(bb))
            ia = set(ID.findall(a))
            ib = set(ID.findall(bb))
            cue_calls += len(unread_bare_set & ia)
            cue_dflow += len(unread_bare_set & ib)
            # 分母必须与 skeleton-matrix.py 同口径：**每个函数体各计一次**
            # （该题未读 gold 裸名数 × 6 个已读体）。若改成按题计一次，
            # 分母缩 6 倍、百分比虚高 6 倍，就与 §4.16.2 的 4.65% 不可比。
            if unread_bare_set:
                tot["S4_calls"]["cue_den"] += len(unread_bare_set)
                tot["S4_dflow"]["cue_den"] += len(unread_bare_set)
            # 参数名指向率（唯一解析口径）
            pn = param_names(txt)
            if pn:
                ptr["representations"] += 1
                ptr["params_total"] += len(pn)
                hit = sum(1 for x in pn if unique_resolve(x, bare_count))
                ptr["params_hit_unread"] += hit
                ptr["params_ambiguous"] += sum(
                    1 for x in pn if x in unread_bare_set and not unique_resolve(x, bare_count))
                if hit:
                    task_hit += 1
        tot["S4_calls"]["tok"] += t_calls
        tot["S4_dflow"]["tok"] += t_dflow
        tot["S4_calls"]["cue"] += cue_calls
        tot["S4_dflow"]["cue"] += cue_dflow
        if unread_bare:
            ptr["tasks"] += 1
            ptr["tasks_with_hit"] += (1 if task_hit else 0)
        per_task.append({"iid": iid, "tokens_S4_calls": t_calls,
                         "tokens_S4_dflow": t_dflow,
                         "cue_S4_calls": cue_calls, "cue_S4_dflow": cue_dflow,
                         "unread_gold_den": len(unread_bare)})
        if verbose and len(per_task) % 60 == 0:
            print("    arm A ... %d/%d" % (len(per_task), len(cache)), flush=True)

    def pct(a, b):
        return (100.0 * a / b) if b else 0.0

    cue_calls = pct(tot["S4_calls"]["cue"], tot["S4_calls"]["cue_den"])
    cue_dflow = pct(tot["S4_dflow"]["cue"], tot["S4_dflow"]["cue_den"])
    tok_calls = max(1, tot["S4_calls"]["tok"])
    tok_dflow = tot["S4_dflow"]["tok"]
    growth = 100.0 * (tok_dflow - tok_calls) / tok_calls
    delta = cue_dflow - cue_calls
    return {
        "n_task": len(per_task),
        "S4_calls": {"tokens": tok_calls, "cue_pct": round(cue_calls, 2)},
        "S4_dflow": {"tokens": tok_dflow, "cue_pct": round(cue_dflow, 2),
                     "token_growth_pct": round(growth, 2)},
        "delta_cue_pp": round(delta, 2),
        "token_growth_pct": round(growth, 2),
        "pointer": {
            "n_representations_with_params": ptr["representations"],
            "params_total": ptr["params_total"],
            "params_hit_unread": ptr["params_hit_unread"],
            "params_ambiguous_same_name": ptr["params_ambiguous"],
            "param_hit_rate_pct": round(pct(ptr["params_hit_unread"],
                                            max(1, ptr["params_total"])), 2),
            "tasks_with_unread_gold": ptr["tasks"],
            "tasks_with_param_hit": ptr["tasks_with_hit"],
            "task_hit_rate_pct": round(pct(ptr["tasks_with_hit"],
                                           max(1, ptr["tasks"])), 2),
            "note": ("参数名指向率 = 表示里出现的参数名/变量名中，能对上「未读 gold "
                     "裸名」的比例。这是**极严格**的口径：要求参数名与 gold 函数名"
                     "字面相同，实际用途可能更宽（参数名能定位到所在文件/类）。"
                     "故它是下界，不是点估计。"),
        },
        "ast": dict(ast_stat),
        "s3_1": {
            "criterion": ("可用线索提升 >= +%.1fpp 且 token 增幅 <= +%.0f%%"
                          % (DELTA_CUE_PP, MAX_TOKEN_GROWTH)),
            "delta_cue_pp": round(delta, 2), "token_growth_pct": round(growth, 2),
            "pass_cue": delta >= DELTA_CUE_PP,
            "pass_token": growth <= MAX_TOKEN_GROWTH,
            "pass": (delta >= DELTA_CUE_PP and growth <= MAX_TOKEN_GROWTH),
        },
        "per_task": per_task,
    }


# ---------------------------------------------------------------- 臂 B 计算
def run_arm_b(cache, gold, world_for, verbose=True):
    """方向 15：窗口内前 K 个候选的骨架去重。

    **一个必须先说清的结构性事实**：去重只改**渲染**，不改**信息**。
    去重把「出现在 >=2 个候选里的词元」提出来写一次，各候选再写自己的差异——
    但每个候选的骨架词元集合在去重前后**完全相同**（并集可精确重建）。
    故：

      · 任何**只依赖骨架集合**的可分性度量，去重前后**按构造必然相同**；
      · 去重能省 token（这是真收益），但它**不可能**改变可分性。

    因此本函数不去伪造「去重前 vs 去重后」两个不同的 AUC（那样比较的是两个
    不同的特征，而不是去重本身），而是：
      1) 报 token 节省率（去重的真实收益）；
      2) 在**单一、去重不变**的距离定义上算一次 AUC，并同时验证
         「去重前后的骨架集合确实相同」——把「AUC 不变」作为**构造性质**报出来，
         而不是当作实测结论。
      3) 另报一个**独立**的参考特征（到共有部分的重合度），标注它是另一个特征，
         不能拿来当「去重的效果」。

    只在「前 K 候选内含未读 gold」的题上算——否则没有正样本，AUC 无定义。
    """
    rng = random.Random(AUC_SEED)
    rows = []
    savings = []
    aucs = []
    pair_shared = []
    skipped = []
    set_identity_ok = 0
    set_identity_total = 0

    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        sl = [(x["path"], x["qname"]) for x in (rec.get("shortlist") or [])]
        cand = sl[:K_CAND]
        if not cand:
            skipped.append({"iid": iid, "reason": "空短名单"})
            continue
        unread = tgt - read
        if not (unread & set(cand)):
            skipped.append({"iid": iid,
                            "reason": "前 %d 候选内无未读 gold" % K_CAND})
            continue

        w = world_for(iid)
        try:
            entries = []
            for (p, q) in cand:
                f = w.function(p, q)
                body = (w.read_function(f, max_lines=60) or "") if f else ""
                entries.append(((p, q), skel_tokens(body)))
        finally:
            w.close()
        if not entries:
            skipped.append({"iid": iid, "reason": "取不到候选体"})
            continue

        plain = plain_render(entries)
        dedup, shared = dedup_render(entries)
        t_plain = len(toks(plain))
        t_dedup = len(toks(dedup))
        if t_plain <= 0:
            continue
        savings.append(100.0 * (t_plain - t_dedup) / t_plain)

        # --- 构造性质验证：去重前后骨架集合必须可精确重建
        # 每行形如 "path::qname | tok tok ..."，必须**先切掉前缀**再取词元，
        # 否则 path/qname 本身会被当成词元混进重建集合（首版就错在这里）。
        set_identity_total += 1
        rebuilt = []
        for x in dedup.splitlines()[1:]:
            tail = x.split(" | ", 1)[1] if " | " in x else ""
            rebuilt.append(set(tail.split()) if tail else set())
        if (len(rebuilt) == len(entries)
                and all(rebuilt[i] | shared == entries[i][1]
                        for i in range(len(entries)))):
            set_identity_ok += 1

        if len(entries) > 1:
            js = []
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    js.append(jaccard(entries[i][1], entries[j][1]))
            if js:
                pair_shared.append(sum(js) / len(js))

        gold_keys = [k for k, _ts in entries if k in unread]
        ngold = [k for k, _ts in entries if k not in unread]
        if not gold_keys or len(ngold) < 3:
            continue

        # 单一、去重不变的距离：候选到窗口内其余候选骨架的平均 (1 - Jaccard)
        def isolation(ts, others):
            if not others:
                return 1.0
            return sum(1.0 - jaccard(ts, o) for o in others) / len(others)

        pos, neg = [], []
        for k, ts in entries:
            others = [t for kk, t in entries if kk != k]
            d = isolation(ts, others)
            (pos if k in gold_keys else neg).append(d)
        neg_s = (rng.sample(neg, min(len(neg), len(pos) * 3))
                 if len(neg) > len(pos) * 3 else neg)
        a = auc_of(pos, neg_s)
        if a is not None:
            aucs.append(a)
            rows.append({"iid": iid, "n_cand": len(entries),
                         "n_gold_in_cand": len(gold_keys),
                         "auc": round(a, 4),
                         "saving_pct": round(_last(savings), 2),
                         "mean_shared_jaccard": (round(pair_shared[-1], 4)
                                                 if pair_shared else None)})
        if verbose and len(savings) % 25 == 0:
            print("    arm B ... %d 题" % len(savings), flush=True)

    def mean(xs):
        return (sum(xs) / len(xs)) if xs else None

    msave = mean(savings)
    mauc = mean(aucs)
    return {
        "n_task_measured": len(savings),
        "n_task_with_auc": len(aucs),
        "n_skipped": len(skipped),
        "skipped": skipped[:20],
        "mean_saving_pct": round(msave, 2) if msave is not None else None,
        "median_saving_pct": (round(sorted(savings)[len(savings) // 2], 2)
                              if savings else None),
        "mean_pair_shared_jaccard": (round(mean(pair_shared), 4)
                                     if pair_shared else None),
        "mean_auc": round(mauc, 4) if mauc is not None else None,
        "K_CAND": K_CAND,
        "set_identity": {
            "checked": set_identity_total,
            "reconstruct_ok": set_identity_ok,
            "rule": "公共段只收「全部候选共有」的词元（n>=2 时）",
            "note": ("去重前后每个候选的骨架词元集合可精确重建，故任何只依赖该集合"
                     "的可分性度量**按构造**与去重无关。这是构造性质，不是实测发现。"
                     "首版把公共段定为「>=2 个候选共有」，那是有损的（0/82 可重建），"
                     "已改为「全部候选共有」。"),
        },
        "s3_2": {
            "criterion": ("token 节省 >= %.0f%% 且 AUC >= %.2f"
                          % (MIN_SAVING_PCT, MIN_AUC)),
            "saving_pct": round(msave, 2) if msave is not None else None,
            "auc": round(mauc, 4) if mauc is not None else None,
            "pass_saving": (msave is not None and msave >= MIN_SAVING_PCT),
            "pass_auc": (mauc is not None and mauc >= MIN_AUC),
            "pass": (msave is not None and mauc is not None
                     and msave >= MIN_SAVING_PCT and mauc >= MIN_AUC),
        },
        "per_task": rows,
    }


def _last(xs):
    return xs[-1] if xs else 0.0

def run_arm_b_budget(cache, gold, world_for, verbose=True):
    """方向 15 的**唯一有意义的扩展测**：去重省下的 token 能换回多少候选。

    为什么必须做这一测：去重只改渲染、不改信息（见 run_arm_b 的 set_identity），
    故「去重前后 AUC」按构造相同，那个比较本身给不出任何信息。
    去重**唯一的**真实用途是：同样 token 预算下装进更多候选。于是可测：

      基线   前 K 个候选，独立渲染（不去重）
      扩展   前 K' 个候选，去重渲染，K' 取使 token 不超过基线的最大值

    然后在两者上算可比性：**这些候选里未读 gold 能被 top-m 孤立度排到的比例**
    （不用 AUC，因为两边的候选数不同，AUC 的分母不可比）。
    """
    rows = []
    extra_gain = []
    skipped = 0
    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unread = tgt - read
        sl = [(x["path"], x["qname"]) for x in (rec.get("shortlist") or [])]
        if not sl or not (unread & set(sl[:K_CAND])):
            skipped += 1
            continue

        w = world_for(iid)
        try:
            bodies = []
            for (p, q) in sl[:K_CAND * 3]:
                f = w.function(p, q)
                bodies.append(((p, q),
                               skel_tokens((w.read_function(f, max_lines=60) or "")
                                           if f else "")))
        finally:
            w.close()
        if len(bodies) < K_CAND:
            continue

        base_entries = bodies[:K_CAND]
        base_toks = len(toks(plain_render(base_entries)))

        # 逐步加候选，去重渲染，直到超预算
        best_k = K_CAND
        for k in range(K_CAND + 1, len(bodies) + 1):
            d, _sh = dedup_render(bodies[:k])
            if len(toks(d)) > base_toks:
                break
            best_k = k
        if best_k <= K_CAND:
            rows.append({"iid": iid, "k_base": K_CAND, "k_dedup": K_CAND,
                         "extra_cands": 0})
            continue

        def topm_hit(entries, m=10):
            """未读 gold 中，能被「孤立度」排进前 m 的个数。"""
            gk = [k for k, _t in entries if k in unread]
            if not gk:
                return 0, 0
            score = {}
            for k, ts in entries:
                others = [t for kk, t in entries if kk != k]
                score[k] = (sum(1.0 - jaccard(ts, o) for o in others) / len(others)
                            if others else 1.0)
            order = sorted(score, key=lambda k: (-score[k], k))[:m]
            return sum(1 for k in gk if k in order), len(gk)

        h1, n1 = topm_hit(base_entries)
        h2, n2 = topm_hit(bodies[:best_k])
        if n1 == n2:
            extra_gain.append(h2 - h1)
        rows.append({"iid": iid, "k_base": K_CAND, "k_dedup": best_k,
                     "extra_cands": best_k - K_CAND,
                     "hit_base": h1, "hit_dedup": h2,
                     "n_gold": n1, "gain": h2 - h1})

        if verbose and len(rows) % 25 == 0:
            print("    arm B budget ... %d 题" % len(rows), flush=True)

    extra = [r["extra_cands"] for r in rows if "extra_cands" in r]
    gains = [r.get("gain", 0) for r in rows]
    return {
        "n_task": len(rows),
        "n_skipped": skipped,
        "mean_extra_candidates": round(sum(extra) / len(extra), 2) if extra else 0,
        "max_extra_candidates": max(extra) if extra else 0,
        "n_task_with_extra": sum(1 for x in extra if x > 0),
        "mean_gold_hit_gain_at_10": round(sum(gains) / len(gains), 3) if gains else 0,
        "n_task_gain_pos": sum(1 for x in gains if x > 0),
        "n_task_gain_neg": sum(1 for x in gains if x < 0),
        "note": ("这是方向 15 唯一能产生非构造性结论的测法：去重省 token → 装更多"
                 "候选 → 未读 gold 能否被孤立度排进前 10。「增益」列按题配对，"
                 "正负都报，不挑样本。"),
        "per_task": rows[:60],
    }

# ---------------------------------------------------------------- 敏感性扫描
def sweep_lines(cache, gold, caps=(4, 8, 12, 16, 24, 32, None)):
    """S3-1 对「调用点截断行数」的敏感性。

    为什么必须扫：截断值若由实现者自选，判据就成了「我选的 cap」的函数，
    而不是方向本身的性质。主口径用不截断（None），本表给出各 cap 下
    (线索提升, token 增幅) 的完整轨迹，让读者自己看有没有任何 cap 能同时达标。
    """
    out = []
    for cap in caps:
        tot_c = tot_d = 0
        cue_c = cue_d = 0
        den = 0
        for rec in cache:
            g = gold.get(rec["iid"]) or {}
            tgt = {(p, q) for (p, q) in g.get("targets", [])}
            read = {(b["path"], b["qname"]) for b in rec["bodies"]}
            ub = {bare(q) for (_p, q) in (tgt - read)}
            if not ub:
                continue
            for b in rec["bodies"]:
                txt = b.get("text") or ""
                a = s4_calls(txt)
                bb, _info = dflow_of(txt, max_lines=cap)
                den += len(ub)      # 每体各计一次，与 skeleton-matrix 同口径
                tot_c += len(toks(a))
                tot_d += len(toks(bb))
                cue_c += len(ub & set(ID.findall(a)))
                cue_d += len(ub & set(ID.findall(bb)))
        if not tot_c or not den:
            continue
        cue_cp = 100.0 * cue_c / den
        cue_dp = 100.0 * cue_d / den
        grow = 100.0 * (tot_d - tot_c) / tot_c
        out.append({
            "cap": cap if cap is not None else "不截断",
            "tokens": tot_d,
            "token_growth_pct": round(grow, 2),
            "cue_pct": round(cue_dp, 2),
            "delta_cue_pp": round(cue_dp - cue_cp, 2),
            "pass_cue": (cue_dp - cue_cp) >= DELTA_CUE_PP,
            "pass_token": grow <= MAX_TOKEN_GROWTH,
            "pass": ((cue_dp - cue_cp) >= DELTA_CUE_PP
                     and grow <= MAX_TOKEN_GROWTH),
        })
    return out

# ---------------------------------------------------------------- 自检
def selfcheck_against_matrix(full_cache):
    """重算 S0_full / S4_calls 五项，必须与 skeleton-matrix.json 逐项相等。

    这是本脚本最重要的自检：它证明「我没有另起一套口径」。

    **必须传全量 cache**（285 题）：skeleton-matrix.json 是在全量上算的，
    用 --limit 的子集去比必然不等，那是口径错误而不是实现错误。
    """
    cache = full_cache
    if not SKELETON_MATRIX.exists():
        return {"pass": False, "reason": "缺 skeleton-matrix.json，无法证明口径一致",
                "details": []}
    ref = {s["scheme"]: s for s in
           json.loads(SKELETON_MATRIX.read_text(encoding="utf-8"))["schemes"]}

    bodies = [b for rec in cache for b in rec["bodies"]]
    idf = idf_of(bodies)
    base_tok = base_ids = base_rare = 0
    agg = {"S0_full": {"tok": 0, "id": 0, "rare": 0, "cue": 0, "den": 0},
           "S4_calls": {"tok": 0, "id": 0, "rare": 0, "cue": 0, "den": 0}}
    gold = E.load_gold(P0.lite_ids())
    for rec in cache:
        g = gold.get(rec["iid"]) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unseen_bare = {bare(q) for (_p, q) in (tgt - read)}
        for b in rec["bodies"]:
            txt = b.get("text") or ""
            ids = set(ID.findall(txt))
            rare = {x for x in ids if idf.get(x, 0) >= RARE_THR_IDF}
            base_tok += len(toks(txt))
            base_ids += len(ids)
            base_rare += len(rare)
            for name, fn in (("S0_full", s0_full), ("S4_calls", s4_calls)):
                s = fn(txt)
                sid = set(ID.findall(s))
                agg[name]["tok"] += len(toks(s))
                agg[name]["id"] += len(ids & sid)
                agg[name]["rare"] += len(rare & sid)
                agg[name]["cue"] += len(unseen_bare & sid)
                agg[name]["den"] += len(unseen_bare)

    details = []
    for name in ("S0_full", "S4_calls"):
        d = agg[name]
        mine = {
            "tokens": max(1, d["tok"]),
            "compress_pct": round(100.0 * max(1, d["tok"]) / max(1, base_tok), 2),
            "id_keep_pct": round(100.0 * d["id"] / max(1, base_ids), 2),
            "rare_keep_pct": round(100.0 * d["rare"] / max(1, base_rare), 2),
            "cue_pct": round(100.0 * d["cue"] / max(1, d["den"]), 2),
        }
        theirs = {k: ref[name][k] for k in
                  ("tokens", "compress_pct", "id_keep_pct", "rare_keep_pct",
                   "cue_pct")}
        ok = all(abs(mine[k] - theirs[k]) <= 1e-6 for k in mine)
        details.append({"scheme": name, "mine": mine, "reference": theirs,
                        "match": ok})
    ok = all(d["match"] for d in details)
    return {"pass": ok, "details": details,
            "reason": ("" if ok else "与 skeleton-matrix.json 不一致 → 口径不同源，"
                                    "结论不得输出"),
            "reference_file": str(SKELETON_MATRIX.relative_to(ROOT))}


# ---------------------------------------------------------------- 主程序
def world_factory():
    """逐题建 P1World（零模型调用）。用完即关，避免 OOM。"""
    def build(iid):
        terms, _text = P0.issue_terms(iid)
        w = P1.P1World(iid, query_mode="single")
        w.build(terms)
        return w
    return build


def main():
    ap = argparse.ArgumentParser(
        description="S3 骨架零调用预筛：方向 14（数据流增强）与方向 15（候选差异）")
    ap.add_argument("--limit", type=int, default=None, help="只跑前 N 题（冒烟）")
    ap.add_argument("--arm", default="ab", choices=("a", "b", "ab"),
                    help="跑哪个臂")
    ap.add_argument("--outdir", default="runs/early-probes/2026-11-12-skeleton-probe")
    ap.add_argument("--cache", default=str(BODIES_CACHE))
    ap.add_argument("--sweep-lines", dest="sweep", action="store_true",
                    default=True,
                    help="附加 S3-1 对调用点截断行数的敏感性扫描（默认开）")
    ap.add_argument("--no-sweep-lines", dest="sweep", action="store_false",
                    help="跳过敏感性扫描")
    args = ap.parse_args()

    outdir = ROOT / args.outdir
    outdir.mkdir(parents=True, exist_ok=True)

    full_cache = json.loads(Path(args.cache).read_text(encoding="utf-8"))
    cache = full_cache[:args.limit] if args.limit else full_cache
    gold = E.load_gold(P0.lite_ids())

    print("=" * 80)
    print("S3 骨架零调用预筛（方向 14 / 15）")
    print("=" * 80)
    print("题数 %d（bodies-cache，每题 6 个已读体）" % len(cache))
    print("分词 pool.tokenize_text | 稀有阈值 IDF>=%.1f | K_CAND=%d"
          % (RARE_THR_IDF, K_CAND))
    print("判据 S3-1: 线索 >= +%.1fpp 且 token 增幅 <= +%.0f%%"
          % (DELTA_CUE_PP, MAX_TOKEN_GROWTH))
    print("判据 S3-2: 节省 >= %.0f%% 且 AUC >= %.2f"
          % (MIN_SAVING_PCT, MIN_AUC))
    print("产物 %s" % outdir)

    # ---- 自检：口径必须与既有矩阵一致
    print("\n自检：重算 S0_full / S4_calls 五项 vs skeleton-matrix.json ...")
    sc = selfcheck_against_matrix(full_cache)
    for d in sc["details"]:
        print("  %-9s %s" % (d["scheme"], "一致" if d["match"] else "不一致"))
        if not d["match"]:
            print("    mine     %s" % d["mine"])
            print("    reference %s" % d["reference"])

    checks = [{"name": "重算口径 == skeleton-matrix.json", "pass": sc["pass"],
               "detail": sc.get("reason") or "五项逐项相等"}]
    verification = {"selfcheck_vs_matrix": sc, "checks": checks}

    if not sc["pass"]:
        failed = [c for c in checks if not c["pass"]]
        summary = {
            "status": "failed",
            "failure_reason": failed,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "script": "scripts/2026-11-12-m8-skeleton-probe.py",
            "note": "口径自检未过，本文件不得引用为结论。",
        }
        (outdir / "result.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "verification.json").write_text(
            json.dumps(verification, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print("\n" + "!" * 74)
        print("硬性自检未通过，拒绝输出结论。已落盘供诊断。")
        print("!" * 74)
        return 2

    result = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "script": "scripts/2026-11-12-m8-skeleton-probe.py",
              "zero_model_calls": True,
              "frozen_constants": {
                  "K_CAND": K_CAND, "RARE_THR_IDF": RARE_THR_IDF,
                  "AUC_SEED": AUC_SEED,
                  "DELTA_CUE_PP": DELTA_CUE_PP,
                  "MAX_TOKEN_GROWTH": MAX_TOKEN_GROWTH,
                  "MIN_SAVING_PCT": MIN_SAVING_PCT, "MIN_AUC": MIN_AUC},
              "n_task_input": len(cache)}

    # ---- 臂 A
    if "a" in args.arm:
        print("\n臂 A（方向 14 数据流增强骨架）...")
        t0 = time.time()
        a = run_arm_a(cache, gold)
        print("  S4_calls token %d，线索 %.2f%%"
              % (a["S4_calls"]["tokens"], a["S4_calls"]["cue_pct"]))
        print("  S4_dflow token %d（%+.2f%%），线索 %.2f%%（%+.2fpp）"
              % (a["S4_dflow"]["tokens"], a["S4_dflow"]["token_growth_pct"],
                 a["S4_dflow"]["cue_pct"], a["delta_cue_pp"]))
        print("  参数名指向率 %.2f%%（%d/%d 个参数名）；题级 %.2f%%"
              % (a["pointer"]["param_hit_rate_pct"],
                 a["pointer"]["params_hit_unread"], a["pointer"]["params_total"],
                 a["pointer"]["task_hit_rate_pct"]))
        print("  AST 解析：%s" % a["ast"])
        print("  S3-1: %s（线索 %s / token %s）"
              % ("通过" if a["s3_1"]["pass"] else "未通过",
                 "达标" if a["s3_1"]["pass_cue"] else "未达标",
                 "达标" if a["s3_1"]["pass_token"] else "未达标"))
        print("  %.0fs" % (time.time() - t0))
        # 派生自检：S4_calls 线索必须等于已发布的 4.65%（分母口径守卫）
        ref_cue = sc["details"][1]["reference"]["cue_pct"] if sc.get("details") else None
        cue_ok = (ref_cue is not None
                  and abs(a["S4_calls"]["cue_pct"] - ref_cue) <= 0.05)
        checks.append({"name": "臂 A 的 S4_calls 线索 == 已发布基线",
                       "pass": cue_ok,
                       "detail": "本脚本 %.2f%% vs matrix %.2f%%（分母口径守卫；"
                                 "按题计分母会虚高约 6 倍）"
                                 % (a["S4_calls"]["cue_pct"], ref_cue or -1)})
        result["arm_a_direction14"] = a
        checks.append({"name": "S3-1", "pass": a["s3_1"]["pass"],
                       "detail": "线索 %+.2fpp（门槛 +%.1f），token %+.2f%%（上限 +%.0f%%）"
                                 % (a["delta_cue_pp"], DELTA_CUE_PP,
                                    a["token_growth_pct"], MAX_TOKEN_GROWTH)})
        if args.sweep:
            print("\n  敏感性：调用点截断行数对 S3-1 的影响")
            sw = sweep_lines(cache, gold)
            print("  %-8s %10s %10s %10s %10s %6s"
                  % ("cap", "token", "增幅", "线索%", "线索pp", "达标"))
            for r in sw:
                print("  %-8s %10d %9.2f%% %9.2f%% %+9.2f %6s"
                      % (r["cap"], r["tokens"], r["token_growth_pct"],
                         r["cue_pct"], r["delta_cue_pp"],
                         "是" if r["pass"] else "否"))
            any_pass = [r for r in sw if r["pass"]]
            print("  有任何 cap 同时达标：%s"
                  % (("是，cap=%s" % [r["cap"] for r in any_pass]) if any_pass
                     else "否 —— 止损不是截断值选出来的"))
            result["arm_a_direction14"]["sensitivity_cap"] = sw
            result["arm_a_direction14"]["any_cap_passes"] = bool(any_pass)

    # ---- 臂 B
    if "b" in args.arm:
        print("\n臂 B（方向 15 候选差异骨架）...")
        t0 = time.time()
        b = run_arm_b(cache, gold, world_factory())
        print("  可测题 %d，有 AUC 的题 %d，跳过 %d"
              % (b["n_task_measured"], b["n_task_with_auc"], b["n_skipped"]))
        print("  token 节省 均值 %.2f%%（中位 %s%%）"
              % (b["mean_saving_pct"], b["median_saving_pct"]))
        print("  两两平均共享 Jaccard %.4f" % (b["mean_pair_shared_jaccard"] or 0))
        print("  gold/非gold AUC %.4f（去重不变的特征，见 set_identity）"
              % (b["mean_auc"] or 0))
        print("  S3-2: %s（节省 %s / AUC %s）"
              % ("通过" if b["s3_2"]["pass"] else "未通过",
                 "达标" if b["s3_2"]["pass_saving"] else "未达标",
                 "达标" if b["s3_2"]["pass_auc"] else "未达标"))
        print("  %.0fs" % (time.time() - t0))

        print("\n  预算扩展（去重的唯一真实用途：省 token 换更多候选）...")
        bb = run_arm_b_budget(cache, gold, world_factory())
        print("  可测题 %d；平均多装 %.2f 个候选（最大 %d，有增益的题 %d）"
              % (bb["n_task"], bb["mean_extra_candidates"],
                 bb["max_extra_candidates"], bb["n_task_with_extra"]))
        print("  未读 gold 进 top-10 的平均增益 %.3f（正 %d 题 / 负 %d 题）"
              % (bb["mean_gold_hit_gain_at_10"], bb["n_task_gain_pos"],
                 bb["n_task_gain_neg"]))
        b["budget_extension"] = bb
        si = b["set_identity"]
        checks.append({"name": "去重前后骨架集合可精确重建（构造性质的前提）",
                       "pass": si["reconstruct_ok"] == si["checked"],
                       "detail": "%d/%d 题可重建" % (si["reconstruct_ok"],
                                                     si["checked"])})
        result["arm_b_direction15"] = b
        checks.append({"name": "S3-2", "pass": b["s3_2"]["pass"],
                       "detail": "节省 %.2f%%（门槛 %.0f%%），AUC %.4f（门槛 %.2f）"
                                 % (b["mean_saving_pct"] or 0, MIN_SAVING_PCT,
                                    b["mean_auc"] or 0, MIN_AUC)})

    # ---- 结论
    verdicts = {}
    if "arm_a_direction14" in result:
        verdicts["direction14"] = ("放行" if result["arm_a_direction14"]["s3_1"]["pass"]
                                   else "止损")
    if "arm_b_direction15" in result:
        verdicts["direction15"] = ("放行" if result["arm_b_direction15"]["s3_2"]["pass"]
                                   else "止损")
    result["verdicts"] = verdicts
    result["verdict_scope"] = ("结论是「该表示是否值得进真实模型对照」，"
                               "不是「该表示有效」。放行不等于有效；"
                               "止损表示连测都不必测。")
    result["caveats"] = [
        "token 为 pool.tokenize_text 口径，对代码段系统性低估（§4.16.7）。"
        "判据用比值（增幅/节省率），比值对该低估不敏感；绝对 token 数不得当 prompt 实测值引用。",
        "可用线索基线本身仅 6.1%（§4.16.3 已认定是真实上限低）。"
        "+1.0pp 是低基线上的相对提升，绝对量仍很小。",
        "AUC 是可分性，不是可用性。AUC 高不说明喂给模型就能提分。",
        "臂 A 的参数名指向率要求「参数名与 gold 函数名字面相同」，是下界，不是点估计。",
        "本脚本零模型调用，gold 只在打分端读，不参与表示构造。",
    ]
    result["verification"] = {"selfcheck_vs_matrix": sc["pass"],
                              "checks": checks}

    (outdir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "verification.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 80)
    print("判定")
    print("=" * 80)
    for k, v in verdicts.items():
        print("  %-12s %s" % (k, v))
    print("\n" + "=" * 80)
    print("自检：")
    for c in checks:
        print("  %s  %s：%s" % ("PASS" if c["pass"] else "FAIL", c["name"],
                                c["detail"]))
    print("=" * 80)
    print("\n产物 %s" % outdir)
    print("  result.json        两个臂的读数、判据结论、口径说明")
    print("  verification.json  口径自检明细")
    print("\n注意：结论是「是否值得进真实模型对照」，不是「该表示有效」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
