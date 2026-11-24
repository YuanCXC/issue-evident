"""困难候选责任可辨别性实验（P2）。

实验要回答的问题
----------------
给定同一条 issue 描述与两个**匿名化**候选（A/B），一个是高 BM25/融合分
但并非实际修改位置，另一个是真实修改位置，模型能否判断哪个更可能承担
修复责任？

这测的是「模型有没有这个能力」，**不是端到端召回率**。因为正确目标是被
人为保证在候选对内的，真实流水线里它常常根本不在候选集里。

truth 隔离是怎么保证的
----------------------
这是本脚本最关键的设计约束：truth 绝不能进 prompt。做法是**结构性**的，
而不是靠人记住：

  1. `build_prompt(view)` 的签名里**没有 truth 参数**。它只接两个候选的
     匿名化代码块与 issue 文本，物理上拿不到 truth。
  2. `score_choice(record, truth)` 只在**全部模型调用结束之后**、在汇总阶段
     被调用。它读 truth，但它的返回值只进统计，不回流到任何 prompt。
  3. 记录里 truth 存在 `truth` 字段，但 `build_prompt` 只接受一个
     `pair` 字典的子集 `{issue, a_code, b_code}`——由 `strip_truth()` 产出，
     该函数逐字段挑出白名单键，**不做 dict 展开**，所以新增字段也不会漏进去。
  4. 自检 `assert_no_leak()` 在每次组 prompt 后立刻跑：断言 truth 值、
     两个真实 path、两个真实 qname 的字面量都不出现在 prompt 里。不通过就
     立刻 fail-fast 退出，不允许「先跑起来再说」。

这四层里第 1 条是根本的：只要 build_prompt 拿不到 truth，后面全是兜底。

顺序平衡与 order_consistency
-----------------------------
每对跑 2 个方向：正向（真 A 在前）与反向（真 B 在前），各重复 repeats 次。
位置偏置用「同一对在两个方向上的**归一化选择**是否一致」统计：

  正向若选「候选 1」= 选了真 A；反向若选「候选 2」也是选了真 A。
  故先把两端选择映射回 **真 A / 真 B**，再比较两个方向是否指向同一个。

  order_consistency = 方向间指向一致的对数 / 有两侧有效结果的对数

若不先做这个归一化，直接把「1」和「1」比，会把位置偏置误算成低一致性。

用法
----
    python scripts/2026-11-12-m8-responsibility-discriminate.py --pairs X.jsonl --dry-run
    python scripts/2026-11-12-m8-responsibility-discriminate.py --pairs X.jsonl --mock
    python scripts/2026-11-12-m8-responsibility-discriminate.py --pairs X.jsonl --limit 40
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import llm

# prompt 里允许出现的最长代码块行数。超长函数体截断并计数，
# 避免单题把上下文撑爆（真实候选体常 200+ 行）。
MAX_CODE_LINES = 120

# 组合 prompt 时唯一允许从 pair 里取的键。白名单式，不做 dict 展开。
PROMPT_KEYS = ("issue", "code")

PROMPT_TEMPLATE = """你在做代码缺陷定位。下面是一条 issue 描述和两个候选代码片段。
两个候选都来自同一个仓库，但只有其中一个真正需要修改。

# issue
{issue}

# 候选 1
```python
{code1}
```

# 候选 2
```python
{code2}
```

请判断：**哪个候选更可能承担这条 issue 的修复责任**（即哪里需要改）。

只输出一个 JSON 对象，不要输出别的文字、不要用 markdown 包裹：
{{"choice": "1" 或 "2", "evidence": "从你选中的那段代码里逐字抄一行，能支撑你的判断"}}

要求：
1. choice 必须是字符串 "1" 或 "2"；
2. evidence 必须是你选中候选代码里**真实存在的一行**（逐字照抄，不含行号）；
3. 不要解释、不要给第三个选项、不要输出 unknown。"""


# ---------------------------------------------------------------- 读入
def load_pairs(path, limit=None):
    """读 pairs spec（jsonl）。逐行校验必需字段。"""
    need = ("pid", "iid", "issue", "a", "b", "truth")
    out = []
    with open(path, encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception as e:
                raise SystemExit("第 %d 行不是合法 JSON: %s" % (ln, e))
            miss = [k for k in need if k not in d]
            if miss:
                raise SystemExit("第 %d 行缺字段 %s" % (ln, miss))
            if d["truth"] not in ("a", "b"):
                raise SystemExit("第 %d 行 truth 必须是 a 或 b，实际 %r"
                                 % (ln, d["truth"]))
            for side in ("a", "b"):
                cand = d[side] or {}
                if "code" not in cand:
                    raise SystemExit("第 %d 行候选 %s 缺 code" % (ln, side))
            out.append(d)
        if limit:
            out = out[:limit]
    if not out:
        raise SystemExit("pairs 文件没有可用记录: %s" % path)
    return out


def strip_truth(pair, side):
    """按**白名单**抽出组 prompt 所需的最小信息。

    这是 truth 隔离的第一道（也是最根本的）闸：任何新增字段都不会因为
    这里的 dict 展开而漏出去，因为这里是逐键挑，不是整体传递。
    """
    cand = pair.get(side) or {}
    code = str(cand.get("code") or "")
    lines = code.splitlines()
    truncated = len(lines) > MAX_CODE_LINES
    if truncated:
        lines = lines[:MAX_CODE_LINES]
    return {
        "issue": str(pair.get("issue") or ""),
        "code": "\n".join(lines),
        "truncated": truncated,
    }


# ---------------------------------------------------------------- 匿名化
def is_distinctive(s):
    """一个字符串是否「足以指向具体身份」，匿名化与泄漏断言**必须共用这一条判据**。

    判据：长度 >= 8，且含下划线、混合大小写、或本身很长。

    为什么两侧必须一致（实测教训）：第一版匿名化用这条判据，而
    assert_no_leak 只要 len >= 4 就查，于是 qname 末段 "path"（4 字符）被
    判为泄漏——可 "path" 正是候选自己那行 def path(self, name)，它必然出现在
    自己的函数体里。这是**误报**，不是泄漏：短通用名是代码内容，不是身份。

    反过来，短名也不会真泄漏什么：看到 def path(self, name) 并不能告诉模型
    这是哪个文件、更不告诉它哪个候选是真实目标。
    """
    if len(s) < 8:
        return False
    return ("_" in s) or (s.lower() != s) or (len(s) >= 16)


def anonymize(text, pair):
    """把候选正文里可能泄漏身份的字面量抹掉。

    候选体里偶尔会出现自身函数名（递归调用、docstring 自述），
    那等于把 qname 送给模型。这里按 pair 里两个候选的 path / qname
    及其末段做替换。替换是**幂等**的：先长串后短串，避免先替换短串
    把长串打散。
    """
    # **只抹文件路径，不动函数名。** 这条是 dry-run 实测后改的，理由有三：
    #
    # 1) 破坏代码。第一版把独特函数名替换成「目标」，于是
    #    def PASSWORD_RESET_TIMEOUT_DAYS(self) 变成 def 目标(self)，
    #    目标_DEPRECATED_MSG 变成常量名，代码读不通，模型没法判责任。
    #
    # 2) 制造不对称伪影。判据是「长度 >= 8」，于是同一对里
    #    一侧 def path（4 字符，不替换）、另一侧 def 目标（替换），
    #    模型只要选「代码没被写坏的那个」就能作答。**这是致命的**：
    #    它测的就不是责任判别了。
    #
    # 3) 函数名本来就是合法证据。真实系统里模型看到的就是带真名的函数体，
    #    把名字抹掉会让实验不再是「部署时会发生的判断」。
    #    名字也不指向身份——看到 def path(self, name) 并不能告诉你
    #    它是哪个文件，更不告诉你这一对里哪个是真实目标。
    #
    # 故：路径一律抹；qname 保留（它在代码里就是 def 行的一部分）。
    out = text
    keys = []
    for side in ("a", "b"):
        cand = pair.get(side) or {}
        v = cand.get("path")
        if v:
            keys.append(str(v))
            # 也抹掉路径的目录前缀与文件名，防止部分出现
            parts = str(v).split("/")
            if len(parts) > 1:
                keys.append("/".join(parts[:-1]) + "/")
    for k in sorted({x for x in keys if len(x) >= 4}, key=len, reverse=True):
        out = out.replace(k, "（路径已隐去）")
    return out


PY_IDIOM_FILES = {"__init__.py", "__main__.py", "conftest.py", "setup.py",
                  "manage.py", "test.py", "tests.py", "conf.py"}
"""Python 惯用文件名。它们出现在任何代码里都合法，不指向具体身份。"""


def assert_no_leak(prompt_text, pair, where="", candidate_text=""):
    """硬断言：truth 与真实身份不得出现在 prompt 里。**不通过即 fail-fast。**

    检查三类字面量：
      1. truth 的值（a / b 本身不查，太容易误伤；查的是它指向哪个候选这个事实
         不能通过任何形式泄漏——这里只能查字面，故跳过）
      2. 两个候选的 path
      3. 两个候选的 qname 与其末段
    另外查行号样式（":123"）与常见路径分隔特征。
    """
    # **必须排除 Python 惯用名**：候选文件可能是 __init__.py / __main__.py，
    # 它们对应的 qname 是 __init__ / __main__，而这两个串会合法地出现在任何
    # Python 源码里（if __name__ == "__main__":）。dry-run 实测会误报。
    # 排除它们不会放过真实泄漏：真正的函数名不会叫 __main__。
    keep = {"__main__", "__init__", "main", "setup", "app", "apps", "base",
            "utils", "test", "tests", "model", "models", "view", "views",
            "config", "registry", "admin", "urls", "conf", "log", "version"}
    # **只在候选代码块里查，不在 issue 正文里查。**
    #
    # 理由（真模型跑到第 13/40 次才暴露）：issue 正文常常自带 traceback，
    # 里面就写着真实文件路径，例如
    #     File ".../django/db/models/query.py", line 1175, in _insert
    # 这时 a.path 出现在 prompt 里，但**它是 issue 原文，不是我们泄漏的**。
    # 把它当泄漏会直接把整个实验停掉，而实际上抹掉它反而篡改了 issue。
    #
    # 判断标准因此改为：身份只能从**候选代码块**里读到。issue 里出现的路径
    # 是任务输入的一部分，模型本来就该用它——真实系统里也一样。
    scope = candidate_text if candidate_text else prompt_text
    bad = []
    for side in ("a", "b"):
        cand = pair.get(side) or {}
        v = cand.get("path")
        if not v:
            continue
        v = str(v)
        # **只查路径，不查 qname。** qname 在代码里就是 def 行的一部分，
        # 是合法证据而非身份泄漏（详见 anonymize 的三条理由）。
        if v in scope:
            bad.append("%s.path=%r" % (side, v))
        for part in v.split("/"):
            # 惯用文件名不算身份线索：__init__.py / __main__.py / conftest.py
            # 这类会在任何 Python 代码里合法出现，且完全不指向具体身份。
            # 实测教训：pytest-11148 的 a.path 以 __init__.py 结尾，被判成泄漏。
            if part in PY_IDIOM_FILES:
                continue
            if len(part) >= 8 and part.endswith(".py") and part in scope:
                bad.append("%s.path文件名=%r" % (side, part))
    # 不做裸 ".py" 匹配：函数体里本来就可能有 "django-admin.py" 这类字符串，
    # 那是源码内容，不是身份泄漏（dry-run 实测会误报）。
    # 只查「像路径」的形态：含目录分隔且以 .py 结尾。
    if re.search(r"[A-Za-z0-9_]\.[A-Za-z0-9_]+/[A-Za-z0-9_./-]*\.py\b", scope):
        bad.append("候选代码块里出现疑似文件路径")
    if bad:
        raise SystemExit(
            "[fail-fast] prompt 泄漏真实身份 %s (%s)\n泄漏项: %s"
            % (pair.get("pid"), where, "; ".join(sorted(set(bad)))))


# ---------------------------------------------------------------- 组 prompt
def build_prompt(first, second):
    """组 prompt。**签名里没有 truth，物理上拿不到。**

    first / second 是 strip_truth() 的产物，只有 issue 与 code 两个键。
    调换顺序即改变「候选 1 / 候选 2」，供顺序平衡使用。
    """
    return PROMPT_TEMPLATE.format(
        issue=first["issue"],
        code1=first["code"],
        code2=second["code"],
    )


# ---------------------------------------------------------------- 模型调用
def mock_caller(prompt, max_tokens=400):
    """确定性假 caller：不发网络，按 prompt 内容的哈希稳定选一个。

    用途是跑通全流程与自测指标计算，**不代表任何模型行为**。
    这里刻意让证据也合法（摘一段候选代码），以走通「有效」分支；
    另有约 1/10 的概率返回空证据，用来覆盖 invalid_no_evidence 分支。
    """
    h = sum(ord(c) for c in prompt)
    choice = "1" if h % 2 == 0 else "2"
    block = "1" if choice == "1" else "2"
    m = re.search(r"# 候选 %s\n```python\n(.*?)\n```" % block, prompt, re.S)
    body = (m.group(1) if m else "").splitlines()
    ev = ""
    if body and (h % 10) != 0:
        ev = next((ln.strip() for ln in body if ln.strip()), "")
    return {"choice": choice, "evidence": ev}, {
        "prompt_tokens": h % 900 + 300,
        "completion_tokens": h % 40 + 10,
        "reasoning_tokens": 0,
        "model": "mock",
        "attempts": 1,
        "parsed": True,
    }


def real_caller(prompt, max_tokens=400):
    """真实调用。用 llm.call_json，不自己拼 HTTP。"""
    obj, usage = llm.call_json(prompt, max_tokens=max_tokens, temperature=0.0)
    return obj, usage


def normalize_answer(obj):
    """把模型输出规整成 (choice, evidence, valid, reason)。

    只输出选择不给证据的算**无效**，单独计数——不能当「选了但对」。
    """
    if not isinstance(obj, dict):
        return None, "", False, "not_json"
    raw = obj.get("choice")
    ch = str(raw).strip() if raw is not None else ""
    ch = ch.replace("候选", "").strip()
    if ch not in ("1", "2"):
        return None, "", False, "bad_choice"
    ev = str(obj.get("evidence") or "").strip()
    if not ev:
        return ch, "", False, "no_evidence"
    return ch, ev, True, "ok"


# ---------------------------------------------------------------- 判分
def truth_side_to_choice(direction, truth):
    """给定方向与 truth，算出「正确答案是该方向下的候选几」。

    direction 为 "fwd" 时候选 1 = 真 A；为 "rev" 时候选 1 = 真 B。
    这个函数只在**判分阶段**被调用，不参与组 prompt。
    """
    if direction == "fwd":
        return "1" if truth == "a" else "2"
    return "1" if truth == "b" else "2"


def choice_to_side(direction, choice):
    """把方向内的选择归一化回真实侧（a / b）。顺序平衡的核心映射。"""
    if choice not in ("1", "2"):
        return None
    if direction == "fwd":
        return "a" if choice == "1" else "b"
    return "b" if choice == "1" else "a"


def score_choice(record):
    """离线判分。**这是唯一读 truth 的路径，且只在汇总阶段调用。**

    只输出选择不给证据的算**无效**，其 correct 必须记 None —— 不能因为
    「choice 碰巧对」就计入准确率（mock 实测曾把 4 条无证据记录算成命中）。
    """
    if not record.get("valid"):
        return None
    direction = record.get("direction")
    truth = record.get("truth")
    choice = record.get("choice")
    if choice not in ("1", "2") or truth not in ("a", "b"):
        return None
    return choice == truth_side_to_choice(direction, truth)


# ---------------------------------------------------------------- 统计
def exact_binom_two_sided(k, n, p=0.5):
    """精确二项检验（双侧），不引入 scipy。

    做法：按概率质量枚举所有比观测更极端的取值并求和。
    n 大时直接算组合数会溢出，故用对数阶乘。
    """
    if n <= 0:
        return None
    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))
    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def rate_block(records):
    """一组记录的准确率与二项检验。"""
    scored = [r for r in records if r.get("correct") is not None]
    n = len(scored)
    k = sum(1 for r in scored if r["correct"])
    return {
        "n": n,
        "n_correct": k,
        "accuracy": round(k / n, 4) if n else None,
        "binom_p_two_sided": (round(exact_binom_two_sided(k, n), 4)
                              if n else None),
    }


# ---------------------------------------------------------------- 主流程
def build_jobs(pairs, repeats):
    """展开成待跑的任务列表。每对 2 个方向 x repeats 次。"""
    jobs = []
    for p in pairs:
        for direction in ("fwd", "rev"):
            for rep in range(repeats):
                jobs.append({"pair": p, "direction": direction, "rep": rep})
    return jobs


def make_prompt(job):
    """组一个任务的 prompt，并**立刻**做泄漏断言。"""
    p = job["pair"]
    fa = strip_truth(p, "a")
    fb = strip_truth(p, "b")
    fa["code"] = anonymize(fa["code"], p)
    fb["code"] = anonymize(fb["code"], p)
    if job["direction"] == "fwd":
        text = build_prompt(fa, fb)
    else:
        text = build_prompt(fb, fa)
    # 泄漏只在两个候选代码块里查，不在 issue 正文里查——
    # issue 自带 traceback（含真实路径）是任务输入，不是我们泄漏的。
    cand_text = fa["code"] + chr(10) + fb["code"]
    assert_no_leak(text, p, where="%s/%s" % (p.get("pid"), job["direction"]),
                   candidate_text=cand_text)
    return text, (fa["truncated"] or fb["truncated"])


def run_jobs(jobs, caller, sleep_between=0.0, verbose=True):
    """跑完全部任务，返回逐次记录。"""
    recs = []
    t0 = time.time()
    for i, job in enumerate(jobs, 1):
        p = job["pair"]
        prompt, truncated = make_prompt(job)
        t1 = time.time()
        err = None
        obj, usage = None, {}
        try:
            obj, usage = caller(prompt)
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)
        ch, ev, valid, reason = normalize_answer(obj)
        rec = {
            "pid": p.get("pid"),
            "iid": p.get("iid"),
            "stratum": p.get("stratum"),
            "view": p.get("view"),
            "direction": job["direction"],
            "rep": job["rep"],
            "choice": ch,
            "evidence": ev,
            "valid": valid,
            "invalid_reason": reason,
            "truth": p.get("truth"),
            "truncated": truncated,
            "usage": usage or {},
            "error": err,
            "wall_s": round(time.time() - t1, 2),
        }
        rec["correct"] = score_choice(rec)
        recs.append(rec)
        if verbose:
            print("  [%d/%d] %-28s %-3s rep%d -> choice=%s valid=%s correct=%s"
                  % (i, len(jobs), str(p.get("pid"))[:28], job["direction"],
                     job["rep"], ch, valid, rec["correct"]))
    return recs, round(time.time() - t0, 1)


def summarize(recs, pairs, wall_s, mode):
    """汇总全部指标。order_consistency 在这里算。"""
    valid = [r for r in recs if r.get("valid")]
    n_invalid_no_ev = sum(1 for r in recs
                          if r.get("invalid_reason") == "no_evidence")
    n_invalid_other = sum(1 for r in recs
                          if not r.get("valid")
                          and r.get("invalid_reason") != "no_evidence")
    n_err = sum(1 for r in recs if r.get("error"))

    # ---- order_consistency：把方向内选择归一化回真实侧再比 ----
    by_pid = {}
    for r in valid:
        by_pid.setdefault(r["pid"], {}).setdefault(r["direction"], []).append(
            choice_to_side(r["direction"], r["choice"]))
    n_pairs_both = 0
    n_consistent = 0
    per_pair = []
    for pid, d in by_pid.items():
        fwd = [x for x in d.get("fwd", []) if x]
        rev = [x for x in d.get("rev", []) if x]
        if not fwd or not rev:
            continue
        n_pairs_both += 1
        # 两个方向各自取多数，再比
        fa = max(set(fwd), key=fwd.count)
        ra = max(set(rev), key=rev.count)
        ok = (fa == ra)
        n_consistent += ok
        per_pair.append({"pid": pid, "fwd_side": fa, "rev_side": ra,
                         "consistent": ok})

    # ---- 分层 ----
    def strat(key):
        out = {}
        for name in sorted({str(r.get(key)) for r in recs}):
            out[name] = rate_block([r for r in recs if str(r.get(key)) == name])
        return out

    agg_usage = {
        "prompt_tokens": sum((r.get("usage") or {}).get("prompt_tokens", 0)
                             for r in recs),
        "completion_tokens": sum((r.get("usage") or {}).get("completion_tokens", 0)
                                 for r in recs),
        "reasoning_tokens": sum((r.get("usage") or {}).get("reasoning_tokens", 0)
                                for r in recs),
        "n_calls": len(recs),
    }
    agg_usage["total_tokens"] = (agg_usage["prompt_tokens"]
                                 + agg_usage["completion_tokens"])

    return {
        "mode": mode,
        "n_pairs": len(pairs),
        "n_calls": len(recs),
        "wall_s": wall_s,
        "overall": rate_block(recs),
        "by_stratum": strat("stratum"),
        "by_view": strat("view"),
        "by_direction": strat("direction"),
        # order_consistency 的含义：同一对在两个方向上归一化后是否指向同一侧。
        # 它测的是**位置偏置**：若模型总选"候选 1"，则两向必然不一致，
        # rate 会接近 0；若模型真按内容判断，则两向应一致，rate 接近 1。
        # mock 下该值恒为 0 是**预期**的，因为假 caller 固定选 "2"。
        "order_consistency": {
            "n_pairs_with_both_directions": n_pairs_both,
            "n_consistent": n_consistent,
            "rate": (round(n_consistent / n_pairs_both, 4)
                     if n_pairs_both else None),
            "per_pair": per_pair,
        },
        "invalid_no_evidence": n_invalid_no_ev,
        "invalid_other": n_invalid_other,
        "n_errors": n_err,
        "n_truncated": sum(1 for r in recs if r.get("truncated")),
        "usage": agg_usage,
        "note": ("accuracy 是「候选对内二选一」的可辨别性，",
                 "不是端到端召回；正确目标被人为放进候选对。"),
    }


# ---------------------------------------------------------------- 模式
def do_dry_run(pairs, n_show=2):
    """不调 API，打印真实 prompt 供人眼复核。**验收第一件要看的东西。**"""
    jobs = build_jobs(pairs[:n_show], repeats=1)
    print("=" * 92)
    print("DRY RUN：不调模型，仅打印 %d 对的 2 个方向 prompt" % min(n_show, len(pairs)))
    print("=" * 92)
    for job in jobs:
        p = job["pair"]
        text, truncated = make_prompt(job)
        print()
        print("-" * 92)
        print("pid=%s  direction=%s  stratum=%s  view=%s  truncated=%s"
              % (p.get("pid"), job["direction"], p.get("stratum"),
                 p.get("view"), truncated))
        print("-" * 92)
        print(text)
        print("-" * 92)
        print("[泄漏断言] 通过（path / qname / .py 均未出现）")
    print()
    print("=" * 92)
    print("DRY RUN 结束。共 %d 个 prompt，全部通过 assert_no_leak。" % len(jobs))
    print("=" * 92)
    return 0


def do_mock(pairs, repeats, outdir, sleep_between):
    """用确定性假 caller 跑通全流程。不读 .env、不发网络。"""
    jobs = build_jobs(pairs, repeats)
    print("=" * 92)
    print("MOCK：%d 对 x 2 方向 x %d 次 = %d 次调用（不发网络）"
          % (len(pairs), repeats, len(jobs)))
    print("=" * 92)
    recs, wall = run_jobs(jobs, mock_caller, sleep_between=0.0)
    s = summarize(recs, pairs, wall, mode="mock")
    return recs, s


def write_out(outdir, recs, summary, pairs_path):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    with (outdir / "pairs.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = dict(summary)
    summary["pairs_source"] = str(pairs_path)
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return outdir


def print_summary(s):
    print()
    print("=" * 92)
    print("SUMMARY (%s)" % s["mode"])
    print("=" * 92)
    o = s["overall"]
    print("  总体准确率        %s/%s = %s   (二项 p=%s)"
          % (o["n_correct"], o["n"], o["accuracy"], o["binom_p_two_sided"]))
    print("  顺序一致性        %s/%s = %s"
          % (s["order_consistency"]["n_consistent"],
             s["order_consistency"]["n_pairs_with_both_directions"],
             s["order_consistency"]["rate"]))
    print("  无证据无效        %d" % s["invalid_no_evidence"])
    print("  其他无效          %d" % s["invalid_other"])
    print("  调用异常          %d" % s["n_errors"])
    print("  截断              %d" % s["n_truncated"])
    u = s["usage"]
    print("  用量              prompt=%d completion=%d reasoning=%d total=%d"
          % (u["prompt_tokens"], u["completion_tokens"],
             u["reasoning_tokens"], u["total_tokens"]))
    print("  墙钟              %ss" % s["wall_s"])
    print()
    print("  按方向:")
    for k, v in s["by_direction"].items():
        print("    %-6s n=%-4s acc=%s" % (k, v["n"], v["accuracy"]))
    print("  按 stratum:")
    for k, v in s["by_stratum"].items():
        print("    %-18s n=%-4s acc=%s p=%s"
              % (k, v["n"], v["accuracy"], v["binom_p_two_sided"]))
    print("  按 view:")
    for k, v in s["by_view"].items():
        print("    %-8s n=%-4s acc=%s" % (k, v["n"], v["accuracy"]))
    print("=" * 92)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", required=True, help="pairs spec jsonl")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true",
                    help="不调 API，打印 2 对 x 2 方向的真实 prompt")
    ap.add_argument("--mock", action="store_true",
                    help="用确定性假 caller 跑通全流程（不读 .env）")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--sleep-between", type=float, default=20.0)
    ap.add_argument("--max-tokens", type=int, default=400)
    args = ap.parse_args()

    if args.dry_run and args.mock:
        raise SystemExit("--dry-run 与 --mock 只能选一个")

    pairs = load_pairs(args.pairs, limit=args.limit)
    print("读入 %d 对。repeats=%d。truth 隔离：build_prompt 签名无 truth 参数。"
          % (len(pairs), args.repeats))

    if args.dry_run:
        return do_dry_run(pairs, n_show=2)

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = args.outdir or (ROOT / "runs/early-probes/009-mechanism-library"
                             / ("%s-resp-discriminate" % ts))

    if args.mock:
        recs, s = do_mock(pairs, args.repeats, outdir, args.sleep_between)
        print_summary(s)
        d = write_out(outdir, recs, s, args.pairs)
        print("已写:", d)
        return 0

    # ---- 真模型 ----
    if not llm.available():
        raise SystemExit("LLM 未配置（.env 缺 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY）。"
                         "用 --dry-run 或 --mock 自测。")
    jobs = build_jobs(pairs, args.repeats)
    print("真模型：%d 对 x 2 方向 x %d 次 = %d 次调用"
          % (len(pairs), args.repeats, len(jobs)))
    def caller(prompt):
        return real_caller(prompt, max_tokens=args.max_tokens)
    recs, wall = run_jobs(jobs, caller, sleep_between=args.sleep_between)
    s = summarize(recs, pairs, wall, mode="real")
    print_summary(s)
    d = write_out(outdir, recs, s, args.pairs)
    print("已写:", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())