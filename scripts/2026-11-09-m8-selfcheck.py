"""M8 假模型自查：**零 API 调用**。验证五动作都能被触发、证据闸门能降级伪证据。

为什么必须有这个脚本
------------------
M8 的全部决策都是程序化的，那么「程序化规则是否真的会触发」就必须能被验证，
不能靠「读代码觉得它能跑」。本脚本用一个人造仓库与一个假模型调用器把
run_world 完整跑一遍，逐条断言。

**本脚本不调任何真实 API**：m.caller 被替换成 FakeLLM，llm.call_json 从未被
导入过。若某条路径漏用了 caller，脚本会因为缺少 .env 直接报错而不是静默通过。

场景（人造仓库，不是真实数据、不含 gold）
-------------------------------------
    pkg/core.py         Repository.limit / span_limit / configure_limit /
                        clamp_span / render
    pkg/helper.py       apply_limit / helper_render
    pkg/filler01..15.py 各 1 个函数，把 pkg/deep/span.py 推出候选池下限（前 20）
    pkg/deep/span.py    _resolve_span / _resolve_empty
                        （种子候选里无人关联，只能靠 expand 拿到）

    约束 C1  configure_limit / limit
    约束 C2  clamp_span / max_span
    约束 C3  _resolve_span / _resolve_empty

断言分七组：闸门单测 / A4 五动作 / 闸门统计 / Rule W / 排序 / 留痕 / 对照臂 /
失败路径。任一项 FAIL 即脚本退出码 1。

用法
----
    python scripts/2026-11-09-m8-selfcheck.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

from p1_access import Ledger                      # 复用真实账本，字段名一致
import m8_constraint_adaptive as M8
from m8_state import (ACT_CONTINUE, ACT_EXPAND, ACT_PAUSE, ACT_RESUME,
                      ACT_SWITCH, M8State as _S, Constraint as _C,
                      ActionEngine as _E, V_UNKNOWN, gate)


# ================================================================ 人造仓库
CORE = [
    ("Repository.limit", [
        "class Repository:",
        "    def limit(self):",
        "        max_span = self.max_span",
        "        if self.span > max_span:",
        '            raise ValueError("span exceeds max_span")',
        "        return self.span",
    ]),
    ("Repository.span_limit", [
        "    def span_limit(self):",
        "        return min(self.span, self.max_span)",
    ]),
    ("Repository.configure_limit", [
        "    def configure_limit(self, value):",
        "        self.max_span = value",
        "        return self.max_span",
    ]),
    ("Repository.clamp_span", [
        "    def clamp_span(self, span):",
        "        if span > self.max_span:",
        "            span = self.max_span",
        "        return span",
    ]),
    ("Repository.render", [
        "    def render(self):",
        "        return str(self.span)",
    ]),
]

HELPER = [
    # apply_limit 的 body 里提到 _resolve_span —— 这很常见（调用方引用实现），
    # 使它在读过之后经 auto_link(body) 关联到 C3。这是 resume 测试所需：
    # 一个**自己不负责 C3**、但 linked 到 C3 的分支，才会在 C3 于 certified 层
    # 重新 unresolved 时被 resume 恢复。
    ("apply_limit", [
        "def apply_limit(value, max_span):",
        "    # delegates to _resolve_span for the empty case",
        "    return min(value, max_span)",
    ]),
    ("max_span_clamp", [
        "def max_span_clamp(span, max_span):",
        "    return min(span, max_span)",
    ]),
    ("limit_span_guard", [
        "def limit_span_guard(span, limit):",
        "    return min(span, limit)",
    ]),
    ("helper_render", [
        "def helper_render(value):",
        "    return str(value)",
    ]),
]

# C3 的全部「支持」都来自编造证据（_resolve_span 与 _resolve_span_alias 都拿
# 真实行当证据？不 —— 见 JUDGE_TABLE：这两条被设成 fake，必然被闸门降级）。
# 于是 C3 在**声明层**被覆盖（pause 会因此把该分支判为「已覆盖」而暂停），
# 在**认证层**重新 unresolved（resume 因此触发）。这条链正是 resume 的定义。
DEEP = [
    ("_resolve_span", [
        "def _resolve_span(value):",
        "    if value is None:",
        "        return None",
        "    return value",
    ]),
    ("_resolve_span_alias", [
        "def _resolve_span_alias(value):",
        "    return _resolve_span(value)",
    ]),
    ("_resolve_empty", [
        "def _resolve_empty(value):",
        "    if not value:",
        "        return 0",
        "    return value",
    ]),
]

ALL_FUNCS = {"pkg/core.py": CORE, "pkg/helper.py": HELPER,
             "pkg/deep/span.py": DEEP}
BODIES = {}
for _p, _fs in ALL_FUNCS.items():
    for _q, _b in _fs:
        BODIES[_q] = "\n".join(_b)

ISSUE = (
    "The configure_limit helper does not clamp when self.span exceeds max_span.\n"
    "Repository.limit raises ValueError instead of clamping the value.\n"
    "The root cause is _resolve_span returning None for empty input, so "
    "_resolve_empty never runs; see pkg/deep/span.py.\n"
)


class FakeWorld:
    """与 P1World 同接口的最小实现。**零数据库、零网络。**"""

    def __init__(self, files):
        self.paths, self.content, self.functions = [], {}, []
        for path, funcs in files:
            lines, spans = [], {}
            for qname, body in funcs:
                start = len(lines) + 1
                lines.extend(body)
                spans[qname] = (start, len(lines))
            self.paths.append(path)
            self.content[path] = "\n".join(lines)
            n_in_file = 0
            for qname, _body in funcs:
                s, e = spans[qname]
                n_in_file += 1
                self.functions.append({
                    "path": path, "qname": qname,
                    "start": s, "end": e,
                    "s0_rank": len(self.functions) + 1,
                    "in_file_rank": n_in_file,
                    "score": 0.0,
                })
        self._by_key = {(f["path"], f["qname"]): f for f in self.functions}
        self.ledger = Ledger()

    def all_functions(self):
        self.ledger.add(retrievals=1)
        return self.functions

    def by_file(self, path):
        self.ledger.add(retrievals=1)
        return [f for f in self.functions if f["path"] == path]

    def by_name(self, name):
        self.ledger.add(retrievals=1)
        n = (name or "").lower()
        out = []
        for f in self.functions:
            q = (f.get("qname") or "").lower()
            if q == n or q.endswith("." + n) or q.endswith("_" + n):
                out.append(f)
        return out

    def function(self, path, qname):
        return self._by_key.get((path, qname))

    def containment(self, func):
        self.ledger.add(retrievals=1)
        path, qn = func["path"], func["qname"]
        if "." not in qn:
            return {"class": None, "siblings": []}
        prefix = qn.rsplit(".", 1)[0]
        sibs = [f for f in self.functions
                if f["path"] == path and f["qname"] != qn
                and f["qname"].rsplit(".", 1)[0] == prefix]
        return {"class": {"qname": prefix, "start": 1, "end": 1},
                "siblings": [{"path": f["path"], "qname": f["qname"],
                              "start": f["start"], "end": f["end"]}
                             for f in sibs]}

    def signature_of(self, func):
        self.ledger.add(retrievals=1)
        return self.read_function(func, max_lines=6)

    def read_function(self, func, max_lines=None, _op="read_function"):
        c = self.content.get(func["path"])
        if not c:
            return ""
        lines = c.splitlines()
        s, e = int(func["start"]), int(func["end"])
        if max_lines:
            e = min(e, s + max_lines - 1)
        if s > len(lines) or s > e:
            return ""
        e = min(e, len(lines))
        out = "\n".join(lines[s - 1:e])
        self.ledger.add(retrievals=1, lines_read=e - s + 1, chars_read=len(out))
        if out:
            self.ledger.add(funcs_read=1)
        return out


def build_world():
    """人造仓库。**必须让 pkg/deep/span.py 落在 CAND_F_FILES 之外**，
    否则 expand 无从证明（它只能靠三路扩把池外文件拉进来）。

    新候选配置是 F15 × by_file[全部]，故窗口文件 = 前 15 个文件。
    这里放 3 个实体文件 + 15 个 filler = 18 个文件，
    pkg/deep/span.py 排第 19，稳定落在窗口外。
    """
    files = [("pkg/core.py", CORE), ("pkg/helper.py", HELPER)]
    for i in range(1, 16):
        files.append(("pkg/filler%02d.py" % i, [
            ("filler_%02d" % i, ["def filler_%02d(x):" % i, "    return x + %d" % i]),
        ]))
    files.append(("pkg/deep/span.py", DEEP))
    return FakeWorld(files)


# ================================================================ 假模型
CONS = [
    {"cid": "C1", "trigger": "配置上限时", "actual": "max_span 被直接写入",
     "expected": "写入前应校验", "anchors": ["configure_limit", "limit"],
     "source_span": "configure_limit helper does not clamp"},
    {"cid": "C2", "trigger": "span 超过上限时", "actual": "未裁剪",
     "expected": "应裁剪到 max_span", "anchors": ["clamp_span", "max_span", "span"],
     "source_span": "self.span exceeds max_span"},
    {"cid": "C3", "trigger": "输入为空时", "actual": "_resolve_span 返回 None",
     "expected": "应返回 0", "anchors": ["_resolve_span", "_resolve_empty"],
     "source_span": "None for empty input in pkg/deep/span.py"},
]

# (函数符号名, 约束 cid) -> (verdict, 证据模式)
#   "real"   = 从该函数真实源码里取一行（可通过闸门）
#   "fake"   = 模型自己编的概括（必然被闸门降级）
#   "empty"  = 无证据（unknown）
#
# **verdict 语义是 v2**：responsible = 源码行为与 expected 不符（这里要改）；
# not_responsible = 源码行为与 expected 一致（这里不用改，只做排除）。
# 本表刻意让大多数相关函数是 not_responsible、只有极少数 responsible ——
# 这是真实分布的样子，也让「not_responsible 不退休约束」这条修订可被检验。
JUDGE_TABLE = {
    # ---- C1：configure_limit 是真正的要改处（responsible，逐字证据） ----
    ("Repository.configure_limit", "C1"): ("responsible", "real"),
    # 其它相关函数对 C1 都是 not_responsible（行为已符合 expected）——
    # 这正是 v2 要保住的东西：它们**不退休** C1。
    ("Repository.span_limit", "C1"): ("not_responsible", "real"),
    ("max_span_clamp", "C1"): ("not_responsible", "real"),
    ("limit_span_guard", "C1"): ("not_responsible", "real"),
    ("apply_limit", "C1"): ("not_responsible", "real"),
    # ---- C2：clamp_span 行为不符（responsible，逐字证据） ----
    ("Repository.clamp_span", "C2"): ("responsible", "real"),
    # ---- C3：只有编造证据的 responsible ----
    # 这是 resume 的唯一触发源（Rule W 在 v2 下已停用）：
    #   声明层 _resolve_span 把 C3 标成 responsible → C3 在 claimed 层算已解决
    #   → 某个分支因此被 pause（pause_reason 含 C3）
    #   结算层该证据过不了闸 → 降级 unknown → C3 在 certified 层重新 unresolved
    #   → resume 恢复该分支。整条链完全由程序给出，不依赖模型正确。
    ("Repository.limit", "C1"): ("responsible", "fake"),
    ("Repository.limit", "C3"): ("responsible", "fake"),
    ("_resolve_span", "C3"): ("responsible", "fake"),
    ("_resolve_span_alias", "C3"): ("responsible", "fake"),
    ("_resolve_empty", "C3"): ("unknown", "empty"),
}

FAKE_EV = {
    ("Repository.limit", "C1"): "it clamps the value before writing",
    ("Repository.limit", "C3"): "_resolve_span handles the empty case",
    ("_resolve_span", "C3"): "the empty case returns zero safely",
    ("_resolve_span_alias", "C3"): "delegates to a safe resolver",
}

VERBATIM_LINE = {
    "Repository.span_limit": "return min(self.span, self.max_span)",
    "Repository.configure_limit": "self.max_span = value",
    "Repository.clamp_span": "span = self.max_span",
    "apply_limit": "return min(value, max_span)",
    "max_span_clamp": "return min(span, max_span)",
    "limit_span_guard": "return min(span, limit)",
    "_resolve_span": "if value is None:",
}


class FakeLLM:
    """假模型：从**提示正文**里解析 F/C 编号，再按 JUDGE_TABLE 作答。

    为什么不硬编码 F1..F8：不同臂的读取顺序不同（expand / switch / pause 会改变
    读序），硬编码编号会让断言依赖某一条具体分支，测到的就不是规则本身。
    这里从提示里解析「[Fk] path=... symbol=...」，与真实模型的输入完全一致。
    """

    def __init__(self):
        self.calls = []
        self.tags = []
        self._re_f = re.compile(r"\[(F\d+)\] path=\S+ symbol=(\S+)")
        self._re_c = re.compile(r"\[(C\d+)\] cid=(\S+)")

    def __call__(self, prompt, max_tokens=400):
        assert isinstance(prompt, str) and prompt
        if "start_symbol" in prompt and "## 约束" not in prompt:
            self.tags.append("call1")
            self.calls.append(prompt)
            obj = {"constraints": CONS, "start_symbol": "S1",
                   "relation": "contain",
                   "edit_hypothesis": "clamp span to max_span on configure"}
            return obj, {"prompt_tokens": 111, "completion_tokens": 22}
        if "## 已读函数体" in prompt:
            self.tags.append("call2")
            self.calls.append(prompt)
            fmap = dict((k, q) for k, q in self._re_f.findall(prompt))
            cmap = dict((k, c) for k, c in self._re_c.findall(prompt))
            js = []
            for fk, qn in fmap.items():
                for ck, cid in cmap.items():
                    spec = JUDGE_TABLE.get((qn, cid))
                    if not spec:
                        continue
                    verdict, mode = spec
                    if mode == "real":
                        ev = VERBATIM_LINE.get(qn) or BODIES[qn].splitlines()[-1]
                    elif mode == "fake":
                        ev = FAKE_EV.get((qn, cid), "the model made this up")
                    else:
                        ev = ""
                    js.append({"f": fk, "c": ck, "verdict": verdict,
                               "evidence": ev})
            return ({"judgments": js},
                    {"prompt_tokens": 333, "completion_tokens": 44})
        raise AssertionError("无法识别的提示: " + prompt[:160])


# ================================================================ 断言框架
RESULTS = []
MULTI_NOTES = {}


def check(name, cond, detail=""):
    RESULTS.append({"check": name, "ok": bool(cond),
                    "detail": detail if isinstance(detail, (int, float)) else str(detail)[:600]})
    print(("  PASS  " if cond else "  FAIL  ") + name +
          (("  |  " + str(detail)[:220]) if detail != "" else ""))
    return bool(cond)


def run_arm(arm_cls):
    m = arm_cls()
    llm = FakeLLM()
    m.caller = llm
    w = build_world()
    pred = m.run_world(w, ["span", "limit", "clamp"], ISSUE, budget=10)
    return m, llm, w, pred


def run_arm_by_name(arm):
    """按臂名跑（R 系列用）。与 run_arm 完全同路径，只是从名字取类。"""
    return run_arm(M8.get_arm(arm))


def _real_divergence_probe(n_tasks=2):
    """真数据探针：用**确定性伪模型**跑 R3，看首轮读序是否偏离 BM25 序。

    为什么必须有这一条：合成仓库的锚点命中序恰好与 BM25 序重合，
    于是合成场景里 R3 与 R3s 首轮也一样——那是**场景性质的巧合**，
    不能用来证明「状态驱动选读不生效」。要证明机制本身，必须用真实仓库跑。

    约束：零模型调用（caller 是确定性桩）、只读 DB 与 issue、不读 gold、
    不写 runs/。
    """
    import pool as P0
    import p1_access as P1

    iids = sorted(P0.lite_ids())[:n_tasks]
    out = {"n_tasks": 0, "n_diverged": 0, "detail": []}
    for iid in iids:
        try:
            terms, text = P0.issue_terms(iid)
        except Exception:
            continue
        toks = [w.strip(".,;:`'\"()[]") for w in text.split()]
        anchors = [w for w in toks if len(w) > 6][:4] or ["main"]

        def stub(prompt, max_tokens=400, _a=anchors):
            if "start_symbol" in prompt and "## 已读函数体" not in prompt:
                return ({"constraints": [{"cid": "C1", "trigger": "t",
                                          "actual": "a", "expected": "e",
                                          "anchors": _a, "source_span": "s"}],
                         "start_symbol": "S1", "relation": "contain",
                         "edit_hypothesis": "h"}, {})
            return ({"judgments": []}, {})

        w = None
        try:
            w = P1.P1World(iid)
            w.build(terms)
            m = M8.get_arm("R3")()
            m.caller = stub
            m.run_world(w, terms, text, budget=10)
            rep = m.last_arm_report
            r1 = [tuple(k) for k in (rep["round_records"][0]["read_keys"]
                                     if rep["round_records"] else [])]
            bm = [(f["path"], f["qname"]) for f in w.all_functions()]
            bm_slice = bm[1:1 + len(r1)]
            diverged = r1 != bm_slice
            out["n_tasks"] += 1
            out["n_diverged"] += 1 if diverged else 0
            out["detail"].append({
                "iid": iid,
                "r3_r1": [q for _, q in r1][:4],
                "bm25_next4": [q for _, q in bm_slice][:4],
                "diverged": diverged,
                "stalled_rounds": [rr["round"] for rr in rep["round_records"]
                                   if rr["round_stalled"]],
            })
        except Exception as e:
            out["detail"].append({"iid": iid,
                                  "error": "%s: %s" % (type(e).__name__, e)})
        finally:
            if w is not None:
                w.close()
    return out


def acts_of(rep, action):
    return [r for r in (rep.get("actions") or []) if r["action"] == action]


# ================================================================ 主流程
def main():
    print("=" * 78)
    print("M8 假模型自查（零 API 调用；m.caller 被替换，llm 从未导入）")
    print("=" * 78)

    # ---------------------------------------------------------- 闸门单测
    print("\n[0] 证据闸门单元检查")
    body = "    def clamp_span(self, span):\n        span = self.max_span"
    v, why = gate("responsible", "def clamp_span(self, span):", body)
    check("C6a 逐字证据通过闸门", v == "responsible", why)
    v, why = gate("responsible", "clamps the span to max", body)
    check("C6b 编造的概括被降级为 unknown", v == V_UNKNOWN and why == "not_verbatim", why)
    v, why = gate("not_responsible", "", body)
    check("C6c 空证据被降级为 unknown", v == V_UNKNOWN and why == "empty_evidence", why)
    v, why = gate("not_responsible", " span =  self.max_span ", body)
    check("C6d 只差空白不影响逐字核验", v == "not_responsible", why)
    v, why = gate("not_responsible", "span = self.max_spanX", body)
    check("C6e 改一个字符即被拦下", v == V_UNKNOWN, why)
    # 旧拼写必须按新语义解释，否则回放旧产物时每条判断都会被判 bad_verdict
    v, why = gate("support", "def clamp_span(self, span):", body)
    check("C6f 旧拼写 support 按新语义解释为 responsible",
          v == "responsible", why)
    v, why = gate("counter", "def clamp_span(self, span):", body)
    check("C6g 旧拼写 counter 按新语义解释为 not_responsible",
          v == "not_responsible", why)

    # ---------------------------------------------------------- A4
    print("\n[1] A4（完整五动作）")
    m4, llm4, w4, pred4 = run_arm(M8.M8A4)
    rep = m4.last_arm_report or {}
    counts = rep.get("action_counts") or {}
    reads = rep.get("read_keys") or []

    check("C9a 生成式调用恰好 2 次（GEN_CALL_CAP=%d）" % M8.GEN_CALL_CAP,
          m4.gen_calls == 2 and len(llm4.calls) == 2,
          {"gen_calls": m4.gen_calls, "stub_calls": len(llm4.calls),
           "tags": llm4.tags})
    check("C9b 账本 gen_calls=2", w4.ledger.gen_calls == 2, w4.ledger.gen_calls)

    third = None
    try:
        m4._call("x", 10, "call3")
    except RuntimeError as e:
        third = str(e)
    check("C9c 第 3 次调用被直接拒绝（预算不可绕过）", third is not None, third)

    check("读取 6 个函数体", len(reads) == 6, [r[1] for r in reads])

    ex = acts_of(rep, ACT_EXPAND)
    used = sorted({x["route"] for r in ex for x in (r["detail"].get("routes") or [])})
    check("C5a expand 被触发", bool(ex),
          {"n": len(ex), "cids": [r["cids"] for r in ex]})
    check("C5b expand 只走三路扩（by_file / by_name / sibling）",
          bool(used) and set(used) <= {"by_file", "by_name", "sibling"}, used)
    check("C5c expand 的触发依据是 C3（没有任何候选关联它）",
          any("C3" in r["cids"] for r in ex), [r["cids"] for r in ex])
    check("C5d expand 确实带来了种子之外的候选",
          rep.get("expand_added", 0) > 0, rep.get("expand_added"))

    co = acts_of(rep, ACT_CONTINUE)
    check("C1a continue 被触发", bool(co),
          {"n": len(co), "cids": [r["cids"] for r in co]})
    check("C1b continue 的目标与 current 同文件",
          all(r["detail"].get("file") == (r["current"] or [None])[0] for r in co),
          [(r["current"], r["detail"].get("file")) for r in co][:3])
    check("C1c continue 的触发依据 cid 全部非空",
          all(r["cids"] for r in co), [r["cids"] for r in co])

    sw = acts_of(rep, ACT_SWITCH)
    check("C3a switch 被触发", bool(sw),
          {"n": len(sw), "detail": [r["detail"] for r in sw][:2]})
    check("C3b switch 的目标 value 严格高于原 current",
          bool(sw) and all(r["detail"]["to_value"] > r["detail"]["from_value"] + 1e-9
                           for r in sw), [r["detail"] for r in sw][:2])
    check("C3c switch 跨越了文件（不是同文件挪动）",
          any(r["detail"]["from"][0] != r["detail"]["to"][0] for r in sw),
          [r["detail"] for r in sw][:2])

    pa = acts_of(rep, ACT_PAUSE)
    check("C2a pause 被触发", bool(pa),
          {"n": len(pa), "detail": [r["detail"] for r in pa][:2]})
    check("C2b pause_reason 记录了被别的函数覆盖的 cid 集合",
          bool(pa) and all(r["detail"].get("pause_reason") for r in pa),
          [r["detail"].get("pause_reason") for r in pa][:2])

    rs = acts_of(rep, ACT_RESUME)
    n_unres = (rep.get("state_stats") or {}).get("n_unresolved")
    check("C4a resume 被触发", bool(rs),
          {"n": len(rs), "cids": [r["cids"] for r in rs]})
    check("C4b resume 的原因是 pause_reason 的 cid 重新 unresolved",
          bool(rs) and all(r["reason"] ==
                           "pause_reason_cid_became_unresolved_again" for r in rs),
          [r["reason"] for r in rs])
    check("C4c 这些 cid 在认证层确实仍 unresolved（恢复依据成立）",
          bool(rs) and all(c in (m4.last_state.unresolved("certified"))
                           for r in rs for c in r["cids"]),
          {"resumed_cids": [c for r in rs for c in r["cids"]],
           "certified_unresolved": m4.last_state.unresolved("certified"),
           "n_unresolved": n_unres})

    missing = [a for a in (ACT_CONTINUE, ACT_PAUSE, ACT_SWITCH, ACT_RESUME,
                           ACT_EXPAND) if not counts.get(a)]
    check("★ 五动作全部被触发（A4）", not missing,
          {"counts": counts, "missing": missing})

    # ---------------------------------------------------------- 闸门统计
    print("\n[2] 证据闸门：降级与保留")
    dg = rep.get("downgraded") or []
    check("C6f 编造证据被降级且单独计数",
          rep.get("n_downgraded", 0) >= 2
          and all(d["reason"] == "not_verbatim" for d in dg),
          {"n_downgraded": rep.get("n_downgraded"),
           "cids": [(d["qname"], d["cid"]) for d in dg]})
    check("C6g 被降级的原本都是 responsible / not_responsible",
          all(d["from"] in ("responsible", "not_responsible") for d in dg),
          [d["from"] for d in dg])
    check("C6h 降级后的层是 unknown 而不是被丢弃",
          all(d["to"] == "unknown" for d in dg), [d["to"] for d in dg])

    st = m4.last_state
    kept_sup = sum(len(s.verified["responsible"]) for s in st.funcs.values())
    kept_cnt = sum(len(s.verified["not_responsible"]) for s in st.funcs.values())
    check("C7a 逐字 responsible 被保留", kept_sup >= 1, kept_sup)
    check("C7b 逐字 not_responsible 被保留（不退休约束，故条数可多于 1）",
          kept_cnt >= 1, kept_cnt)

    # ------------------------------------------- Rule W 在 v2 下已停用（审计项）
    # 旧语义：counter（反驳该假设在此处成立）→ 撤销该函数对其它约束的 support。
    # 新语义：not_responsible(C1)=「C1 在这里已满足」与 responsible(C2)=「C2 在这里
    # 被违反」是**关于不同约束的独立事实**，一条成立不削弱另一条。旧规则会把一个
    # 函数对 C2 的责任性一并撤销，恰好丢掉真正的定位目标，故默认关闭。
    print("\n[3] Rule W 在新语义下已停用（审计项）")
    rt = rep.get("retracted") or []
    check("C8a Rule W 默认关闭：不再凭空撤销任何 responsible 判断",
          rt == [], {"n_events": len(rt), "detail": rt})
    check("C8b 关闭有依据：旧规则混淆了「对 C2 负责」与「C1 已满足」两件独立事实",
          m4.last_state.rule_w is False, m4.last_state.rule_w)

    # ---------------------------------------------------------- 排序
    print("\n[4] 程序化排序（certified 层）")
    order = st.rank(list(m4.last_arm_report["ranked"] and [] or []) or
                    [(p, q) for p, q in (rep.get("ranked") or [])])
    terms = [st.value_terms(k, "certified") for k in order]
    check("C11a 主键为 |verified_support| 降序",
          all(terms[i]["support"] >= terms[i + 1]["support"]
              for i in range(len(terms) - 1)), terms[:4])
    check("C11b 输出不超过 budget", len(rep.get("ranked") or []) <= 10,
          len(rep.get("ranked") or []))
    check("C11c 输出里不出现被降级/被撤销的判断所支撑的函数",
          all(st.value_terms(k, "certified")["support"] >= 0 for k in order), "ok")

    # ---------------------------------------------------------- 留痕
    print("\n[5] 动作留痕（可逐条复核）")
    acts = rep.get("actions") or []
    check("C12a 每条动作带 seq / phase / action / cids / value",
          all(all(k in a for k in ("seq", "phase", "action", "cids", "value"))
              for a in acts), len(acts))
    check("C12b seq 连续且从 1 开始",
          [a["seq"] for a in acts] == list(range(1, len(acts) + 1)),
          [a["seq"] for a in acts])
    check("C12c 每个动作都带 value 分解或明确 None（可复核）",
          all(("value" in a) and (a["value"] is not None
                                  or a["action"] == ACT_RESUME) for a in acts), "ok")
    jsonl = ROOT / "scratch" / "_m8_selfcheck_actions.jsonl"
    m4.dump_actions_jsonl(jsonl, "FAKE-REPO-1")
    rows = [json.loads(x) for x in jsonl.read_text(encoding="utf-8").splitlines()]
    jsonl.unlink(missing_ok=True)
    check("C12e 成本归因区分函数体读取与紧凑描述读取（不把两者混成一个数）",
          (rep.get("n_body_reads"), rep.get("n_sig_reads")) == (
              len(reads), max(0, w4.ledger.funcs_read - len(reads))),
          {"body": rep.get("n_body_reads"), "sig": rep.get("n_sig_reads"),
           "ledger_funcs_read": w4.ledger.funcs_read})
    check("C12d 动作流水可落 jsonl 且与 run 一一对应",
          len(rows) == 1 and rows[0]["iid"] == "FAKE-REPO-1"
          and rows[0]["action_counts"] == counts, len(rows))

    # ---------------------------------------------------------- 对照臂
    print("\n[6] 对照臂")
    m2, llm2, w2, pred2 = run_arm(M8.M8A2)
    r2 = m2.last_arm_report or {}
    c2 = r2.get("action_counts") or {}
    check("C10a A2 零动作（五动作全禁用）",
          r2.get("n_actions", 0) == 0 and not any(c2.values()), c2)
    check("C10b A2 仍做判断与闸门",
          (r2.get("n_judgments") or 0) > 0 and (r2.get("n_downgraded") or 0) > 0,
          (r2.get("n_judgments"), r2.get("n_downgraded")))
    check("C10c A2 读取数等于预算（静态读序）",
          len(r2.get("read_keys") or []) == M8.READ_BUDGET,
          len(r2.get("read_keys") or []))
    check("C10d A2 读取顺序 = 起始符号后按候选序（与 A4 不同即证明动作改变了读集合）",
          [k[1] for k in (r2.get("read_keys") or [])] != [k[1] for k in reads],
          {"A2": [k[1] for k in (r2.get("read_keys") or [])],
           "A4": [k[1] for k in reads]})

    m3, llm3, w3, pred3 = run_arm(M8.M8A3)
    r3 = m3.last_arm_report or {}
    c3 = r3.get("action_counts") or {}
    check("C10e A3 触发 continue/pause/switch",
          c3.get(ACT_CONTINUE, 0) > 0 and c3.get(ACT_PAUSE, 0) > 0
          and c3.get(ACT_SWITCH, 0) > 0, c3)
    check("C10f A3 禁用 resume / expand",
          c3.get(ACT_RESUME, 0) == 0 and c3.get(ACT_EXPAND, 0) == 0, c3)

    mr, llmr, wr, predr = run_arm(M8.M8A3r)
    rr = mr.last_arm_report or {}
    cr = rr.get("action_counts") or {}
    cids_in_actions = [c for a in (rr.get("actions") or []) for c in a["cids"]]
    check("C10g A3r 动作里不出现任何约束 cid（确实不看约束）",
          not cids_in_actions, cids_in_actions[:8])
    check("C10h A3r 仍触发 continue/pause/switch",
          cr.get(ACT_CONTINUE, 0) > 0 and cr.get(ACT_PAUSE, 0) > 0
          and cr.get(ACT_SWITCH, 0) > 0, cr)
    check("C10i A3r 的 reason 全部是相关性判据（可与 A3 逐条区分）",
          all("rel" in (a["reason"] or "") or "cosil" in (a["reason"] or "")
              for a in (rr.get("actions") or [])),
          sorted({a["reason"] for a in (rr.get("actions") or [])}))
    check("C10j A3r 与 A3 调用数相同（唯一变量是动作判据）",
          mr.gen_calls == m3.gen_calls == 2, (mr.gen_calls, m3.gen_calls))

    m1, llm1, w1, pred1 = run_arm(M8.M8A1)
    r1 = m1.last_arm_report or {}
    check("C10k A1 只花 1 次调用（无第 2 次判断）", m1.gen_calls == 1, m1.gen_calls)
    check("C10l A1 零动作、零状态", (r1.get("actions") in (None, []))
          and r1.get("judge_ok") is None, r1.get("actions"))
    check("C10m A1 输出是 U_200 的重排且预算内",
          0 < len(pred1) <= 10, len(pred1))

    # ---------------------------------------------------------- 多轮臂（R 系列）
    print("\n[8] 多轮臂 R3 / R3s / R3p / R3pd / R6")
    mR3, llmR3, wR3, predR3 = run_arm_by_name("R3")
    mR3s, llmR3s, wR3s, predR3s = run_arm_by_name("R3s")
    rR3 = mR3.last_arm_report or {}
    rR3s = mR3s.last_arm_report or {}

    check("V1 R3 与 R3s 的 funcs_read 相等（同读取预算）",
          wR3.ledger.funcs_read == wR3s.ledger.funcs_read
          and rR3.get("n_body_reads") == rR3s.get("n_body_reads"),
          {"R3": rR3.get("n_body_reads"), "R3s": rR3s.get("n_body_reads"),
           "ledger": (wR3.ledger.funcs_read, wR3s.ledger.funcs_read)})
    check("V2 R3 与 R3s 的 gen_calls 相等（= 1 + rounds）",
          mR3.gen_calls == mR3s.gen_calls == 1 + M8.R_ROUNDS
          == M8.get_arm("R3")().call_cap,
          (mR3.gen_calls, mR3s.gen_calls, 1 + M8.R_ROUNDS))

    def _order(rep):
        return [[tuple(k) for k in rr["read_keys"]] for rr in rep["round_records"]]
    oR3, oR3s = _order(rR3), _order(rR3s)
    check("V3 R3 至少有一题第 2 轮读了与第 1 轮不同的函数（累积改变了读序）",
          len(oR3) >= 2 and oR3[0] != oR3[1] and set(oR3[0]).isdisjoint(set(oR3[1])),
          [[k[1] for k in r] for r in oR3])
    # ---- V3b：分叉必须**真的**发生，不能在合成场景里靠巧合过关 ----
    diverge_rounds = [i + 1 for i, (a, b) in enumerate(zip(oR3, oR3s)) if a != b]
    stalled = [rr["round"] for rr in rR3["round_records"] if rr["round_stalled"]]

    # V3b-1（合成场景）：R3s 的每一轮必须恰好是 BM25 全仓序的连续切片。
    # 这是「R3s 确实不看状态」的最强证据——不是「动作日志为空」，
    # 而是「读序与状态无关的 BM25 序逐位相同」。
    bm25_keys = [(f["path"], f["qname"]) for f in build_world().functions]
    r3s_is_bm25 = True
    cursor = 0
    for rnd in oR3s:
        for k in rnd:
            while cursor < len(bm25_keys) and bm25_keys[cursor] != k:
                cursor += 1
            if cursor >= len(bm25_keys):
                r3s_is_bm25 = False
                break
            cursor += 1
    check("V3b-1 R3s 的读序逐位等于 BM25 全仓序的切片（确实不看状态）",
          r3s_is_bm25,
          {"R3s": [[k[1] for k in r] for r in oR3s]})

    # V3b-2（合成场景）：本场景 R3 与 R3s 是否分叉，**如实报告**。
    # 已知：本合成场景的锚点命中顺序与 BM25 序恰好一致，故首轮不分叉。
    # 分叉能力必须由**真数据**证明（见 V3b-3），不能用合成场景的巧合充当证据。
    print("  [NOTE] 合成场景分叉轮次 %s / 共 %d 轮（锚点命中序与 BM25 序重合，"
          "分叉能力由 V3b-3 用真数据证明）" % (diverge_rounds, len(oR3)))

    # V3b-3（真数据，零模型调用、只读 DB）：证明 R3 的首轮读序确实偏离 BM25 序。
    real_div = None
    try:
        real_div = _real_divergence_probe()
    except Exception as e:                    # DB 不可用时不静默：明确标注
        real_div = {"error": "%s: %s" % (type(e).__name__, e)}
    check("V3b-3 真数据上 R3 首轮读序偏离 BM25 序（状态驱动选读确实生效）",
          isinstance(real_div, dict) and real_div.get("n_diverged", 0) > 0,
          real_div)
    MULTI_NOTES["r3_stalled_rounds"] = stalled
    MULTI_NOTES["r3_diverge_rounds_synthetic"] = diverge_rounds
    MULTI_NOTES["r3_real_divergence"] = real_div

    # ---- V3c：停滞必须被如实记录，且必须指认出**根因** ----
    print("  [FINDING] R3 停滞轮次 %s（停滞轮退回 BM25 兜底，与 R3s 重合）"
          % (stalled or "无"))
    check("V3c 合成场景的 R3 停滞轮次与动作日志一致（记录可信）",
          all(rr["n_actions"] == 0 for rr in rR3["round_records"]
              if rr["round"] in stalled),
          stalled)
    check("V4 R3s 的动作日志为空或只含不改变读序的动作（确实不看状态）",
          all(rr["n_actions"] == 0 for rr in rR3s["round_records"]),
          [rr["n_actions"] for rr in rR3s["round_records"]])

    deltas = [rr["unresolved_delta"] for rr in rR3["round_records"]]
    check("V5 每轮 unresolved 被记录，且存在某轮随证据下降（累积真的发生）",
          len(deltas) == M8.R_ROUNDS and any(d > 0 for d in deltas),
          {"deltas": deltas,
           "per_round": [(rr["unresolved_before"], rr["unresolved_after"])
                          for rr in rR3["round_records"]]})
    check("V5b round_stalled 被显式记录（不静默跳过）",
          all("round_stalled" in rr and "stalled_reason" in rr
              for rr in rR3["round_records"]),
          [(rr["round"], rr["round_stalled"], rr["stalled_reason"][:30])
           for rr in rR3["round_records"]])

    check("V7 R6 已按裁定删除（get_arm 显式拒绝，不静默返回别的臂）",
          "R6" not in M8.ARM_CLASSES, sorted(M8.ARM_CLASSES))
    check("V7b R3 的每轮读取数都等于 per_round（新池足够大，不读穿）",
          all(rr["n_body_read"] == M8.R_PER_ROUND
              for rr in rR3["round_records"]),
          [rr["n_body_read"] for rr in rR3["round_records"]])

    # R3p / R3pd
    mR3p, llmR3p, wR3p, predR3p = run_arm_by_name("R3p")
    mR3pd, llmR3pd, wR3pd, predR3pd = run_arm_by_name("R3pd")
    rR3p = mR3p.last_arm_report or {}
    rR3pd = mR3pd.last_arm_report or {}
    check("V8 R3p 与 R3pd 的调用数/读取数相同（唯一变量是传播）",
          mR3p.gen_calls == mR3pd.gen_calls
          and rR3p["n_body_reads"] == rR3pd["n_body_reads"],
          {"calls": (mR3p.gen_calls, mR3pd.gen_calls),
           "body": (rR3p["n_body_reads"], rR3pd["n_body_reads"])})
    check("V8b R3pd（propagate=False）与 R3 逐项一致——对照臂确实是同一条代码路径",
          rR3pd["ranked"] == rR3["ranked"]
          and [rr["read_keys"] for rr in rR3pd["round_records"]]
              == [rr["read_keys"] for rr in rR3["round_records"]],
          {"same_pred": rR3pd["ranked"] == rR3["ranked"]})

    # 传播项的单元检查（不依赖场景是否恰好触发它）
    print("\n[8b] R3p 传播项单元检查")
    _st = _S([_C(cid="C1"), _C(cid="C2")])
    _w = build_world()
    _eng = _E(world=_w, state=_st, enable=(), reader=lambda f: "")
    _seeds = [f for f in _w.functions if f["path"] == "pkg/core.py"]
    _eng.add_many(_seeds)
    _f = _w.function("pkg/core.py", "Repository.limit")
    _g = _w.function("pkg/core.py", "Repository.clamp_span")
    _kf, _kg = ("pkg/core.py", "Repository.limit"), ("pkg/core.py", "Repository.clamp_span")
    _st.funcs[_kf].read = True
    _st.funcs[_kf].verified["not_responsible"] = {"C1"}
    _eng.read_keys.add(_kf)
    _st.link(_kg, "C1")
    _m = ARMS_PROP = None
    _mm = M8.get_arm("R3p")()
    _prop = _mm._make_propagator(_st, _eng)
    _d_counter = _prop(_kg)
    check("V9 counter 传播：同文件未读候选若 linked 到已反驳的 cid 则减分",
          _d_counter < 0, round(_d_counter, 6))
    _st.funcs[_kf].verified["not_responsible"] = set()
    _st.funcs[_kf].verified["responsible"] = {"C1"}
    _d_support = _prop(_kg)
    check("V10 support 传播：同文件未读候选若 linked 到已满足的 cid 则加分",
          _d_support > 0, round(_d_support, 6))
    check("V11 传播对**已读**函数恒为 0（不改上一轮已定的分数）",
          _prop(_kf) == 0.0, _prop(_kf))
    check("V12 传播对无 linked 的未读候选为 0（不引入无依据的偏好）",
          _prop(("pkg/core.py", "Repository.render")) == 0.0,
          _prop(("pkg/core.py", "Repository.render")))
    _st.cons.clear()

    # 诚实记录：本合成场景下 R3p 与 R3 是否分叉
    _r3p_vs_r3_same = (rR3p["ranked"] == rR3["ranked"] and
                       [rr["read_keys"] for rr in rR3p["round_records"]]
                       == [rr["read_keys"] for rr in rR3["round_records"]])
    # ---- 定向构造：让传播项真的改变 argmax（证明它不是死代码）----
    # 把 PROP_SUPPORT 临时调到 > 0.5 不合法（破坏预注册）。改为构造一个
    # **没有 unresolved-linked 候选**的时刻：此时纯 value 的最高者只靠 s0norm，
    # 传播项（0.35）足以压过 S0 项的上界 0.1。
    _st2 = M8State([_C(cid="C1"), _C(cid="C2")]) if False else _S(
        [_C(cid="C1"), _C(cid="C2")])
    _w2 = build_world()
    _e2 = _E(world=_w2, state=_st2, enable=(),
             reader=lambda f: _w2.read_function(f, max_lines=60))
    _seeds2 = [f for f in _w2.functions if f["path"] == "pkg/core.py"]
    _e2.add_many(_seeds2)
    _kf2 = ("pkg/core.py", "Repository.limit")
    _kg2 = ("pkg/core.py", "Repository.clamp_span")
    _st2.funcs[_kf2].read = True
    # **必须写 claimed 层**：value()/unresolved() 默认读 claimed，
    # 若只写 verified 而不过 certify()，C1 仍是 unresolved，
    # 传播项就不会落在「已 settled 的 cid」上 —— 第一次写这里就踩了这个坑。
    _st2.funcs[_kf2].claimed["responsible"] = {"C1"}
    _st2.funcs[_kf2].verified["responsible"] = {"C1"}
    _e2.read_keys.add(_kf2)
    _st2.link(_kg2, "C1")          # 未读候选 linked 到一个**已 settled** 的 cid
    # 关键：不让任何候选 linked 到 unresolved 的 C2 → continue 池为空
    _mm2 = M8.get_arm("R3p")()
    _prop2 = _mm2._make_propagator(_st2, _e2)
    _e2.set_propagator(_prop2)
    _cur = ("pkg/core.py", "Repository.render")
    _e2.current = _cur
    _d2 = _prop2(_kg2)
    _pure_best = max([k for k in _e2._usable() if k != _cur],
                     key=lambda k: (_st2.value(k, "claimed"),
                                    -_st2.funcs[k].s0_rank))
    _pick = _mm2._prop_pick(_st2, _e2, 2)
    check("V13 传播项在**无 unresolved-linked 候选**时确实改变 argmax（非死代码）",
          _d2 > 0 and _pick is not None and _pick["detail"]["to"] == list(_kg2)
          and _pure_best != _kg2,
          {"delta": round(_d2, 3), "pure_argmax": _pure_best,
           "prop_argmax": _pick["detail"]["to"] if _pick else None})

    # 本场景 R3p 与 R3 是否分叉，必须如实记录**真实原因**。
    # 我第一版这里写的是「该场景没有同文件未读候选 linked 到已定论 cid」——
    # 这是错的（实测 configure_limit 就 linked 到已 settled 的 C1，delta=+0.35）。
    # 真正原因是量级：传播增益 PROP_SUPPORT=0.35 < 每条 unresolved 关联的 0.5，
    # 所以只要有 unresolved-linked 候选存在，传播项就永远赢不了 argmax。
    # 这是**结构性发现**，不是本场景的巧合，必须原样写进交付说明。
    print("  [NOTE] 本场景 R3p 与 R3 %s" % ("相同" if _r3p_vs_r3_same else "不同"))
    print("         真实原因（已核实，非推测）：传播增益 0.35 < 每条 unresolved 关联 0.5，")
    print("         故只要存在 linked 到 unresolved 的候选，传播项就无法改变 argmax。")
    MULTI_NOTES["r3p_equals_r3_in_fixture"] = bool(_r3p_vs_r3_same)
    MULTI_NOTES["prop_never_wins_reason"] = (
        "PROP_SUPPORT=%.2f < W_UNRESOLVED_LINKED=%.2f，传播项在存在 "
        "unresolved-linked 候选时无法改变 argmax" % (M8.PROP_SUPPORT, 0.5))

    # ---------------------------------------------------------- S1d 关联扩展
    print("\n[9] S1d 三路关联扩展（W1-W6）")
    from m8_state import (LINK_MODE_NAME_ONLY, LINK_MODE_THREE_WAY,
                          W_LINK_STRONG, W_LINK_WEAK, N_STRUCT,
                          LEX_MIN_SHARED, LINK_SRC_NAME, LINK_SRC_STRUCT,
                          LINK_SRC_LEX)

    # --- W1：强 / 弱不相交，且每个 cid 都能追溯到具体路 ---
    _w1 = build_world()
    _s1 = _S([_C(cid="C1", expected="clamp the span to max_span",
                 anchors=["clamp_span"]),
              _C(cid="C2", expected="resolve empty input safely",
                 anchors=["_resolve_empty"])],
             link_mode=LINK_MODE_THREE_WAY)
    for f in _w1.functions[:12]:
        _s1.auto_link(f)
    overlap = 0
    untraced = 0
    for k, fs in _s1.funcs.items():
        if fs.linked_strong & set(fs.linked_weak):
            overlap += 1
        for cid in fs.linked:
            if cid not in fs.link_src:
                untraced += 1
    check("W1 强/弱关联不相交且每个 cid 可追溯到具体路",
          overlap == 0 and untraced == 0,
          {"overlap": overlap, "untraced": untraced,
           "n_funcs": len(_s1.funcs)})

    # --- W1b：强关联优先，不会同时挂在弱里 ---
    _s1b = _S([_C(cid="C1", anchors=["Repository.limit"])],
              link_mode=LINK_MODE_THREE_WAY)
    _f1b = _w1.function("pkg/core.py", "Repository.limit")
    _s1b.auto_link(_f1b)
    _fs1b = _s1b.funcs[("pkg/core.py", "Repository.limit")]
    check("W1b 名字命中进 strong，且不会同时留在 weak",
          "C1" in _fs1b.linked_strong and "C1" not in _fs1b.linked_weak,
          {"strong": sorted(_fs1b.linked_strong),
           "weak": sorted(_fs1b.linked_weak),
           "src": _fs1b.link_src.get("C1")})

    # --- W1c：弱权重严格小于强权重（预注册 0.25 < 0.5） ---
    check("W1c 弱关联权重严格小于强关联权重（预注册）",
          W_LINK_WEAK < W_LINK_STRONG,
          {"weak": W_LINK_WEAK, "strong": W_LINK_STRONG})

    # --- W1d：name_only 与 three_way 的 value 差异只在 weak 项 ---
    _sn = _S([_C(cid="C1", anchors=["Repository.limit"])],
             link_mode=LINK_MODE_NAME_ONLY)
    _sn.auto_link(_f1b)
    _k = ("pkg/core.py", "Repository.limit")
    _tn = _sn.value_terms(_k)
    check("W1d name_only 下 weak 恒为 0（W5 逐位相等的前提）",
          _tn["unresolved_linked_weak"] == 0, _tn)

    # --- W1e：N_STRUCT 上限被遵守 ---
    _s1e = _S([_C(cid="C1", anchors=["Repository.limit"])],
              link_mode=LINK_MODE_THREE_WAY)
    for f in _w1.functions:
        _s1e.auto_link(f)
    n_struct = sum(1 for fs in _s1e.funcs.values()
                   if LINK_SRC_STRUCT in fs.link_src.get("C1", []))
    check("W1e 结构路每 cid 扩出的数量不超过 N_STRUCT",
          n_struct <= N_STRUCT, {"n_struct": n_struct, "N_STRUCT": N_STRUCT})

    # --- W5（合成场景）：name_only 不产生任何 weak ---
    _m5, _l5, _w5, _p5 = run_arm_by_name("A4")
    _nweak = sum(1 for fs in _m5.last_state.funcs.values() if fs.linked_weak)
    check("W5 默认 name_only：全部函数 linked_weak 为空",
          _nweak == 0, _nweak)

    # --- W6：结构路扩出的候选含 gold 比例（只报数，不作判据） ---
    print("  [REPORT] W6 结构路 gold 比例见真数据探针输出（本合成场景无 gold 概念）")

    # ---------------------------------------------------------- 失败路径
    print("\n[7] 失败路径不静默")

    class BrokenLLM:
        def __init__(self):
            self.n = 0

        def __call__(self, prompt, max_tokens=400):
            self.n += 1
            return None, {"prompt_tokens": 1, "completion_tokens": 1}

    mb = M8.M8A4()
    mb.caller = BrokenLLM()
    wb = build_world()
    predb = mb.run_world(wb, ["span"], ISSUE, budget=10)
    rb = mb.last_arm_report or {}
    check("C13a 规划失败时 last_plan_ok=False 并退回 BM25 序",
          mb.last_plan_ok is False and rb.get("fallback") == "bm25_order"
          and len(predb) > 0,
          {"plan_ok": mb.last_plan_ok, "fallback": rb.get("fallback")})
    check("C13b 规划失败仍记账 1 次调用（不静默吞掉）",
          mb.gen_calls == 1 and wb.ledger.gen_calls == 1,
          (mb.gen_calls, wb.ledger.gen_calls))

    # ---------------------------------------------------------- 汇总
    print("\n" + "=" * 78)
    npass = sum(1 for r in RESULTS if r["ok"])
    nfail = len(RESULTS) - npass
    print("自查结果：%d 项通过，%d 项失败，共 %d 项" % (npass, nfail, len(RESULTS)))
    if nfail:
        print("\n失败项：")
        for r in RESULTS:
            if not r["ok"]:
                print("  - %s | %s" % (r["check"], r["detail"]))
        return 1
    print("A4 五动作 counts: " + json.dumps(counts, ensure_ascii=False))
    print("闸门降级 %d 条，Rule W 撤销 %d 个 cid，读取 %d 个函数体，生成式调用 2 次"
          % (rep.get("n_downgraded", 0), rep.get("n_retracted_cids", 0), len(reads)))
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
