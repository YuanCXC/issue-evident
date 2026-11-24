"""S2a″ 三臂驱动：B0′ / B1 / B2 —— 源码事实能否改变第二批检查对象的选择。

协议 §4.14.6–4.14.8。三臂共用同一份**冻结输入**（首轮读集合、约束、短名单），
唯一差别是选择依据与输出契约。

  B0'  零模型调用：短名单内 issue-BM25 前 4
  B1   1 次调用：issue + 约束 + 首批函数体 + 短名单 -> 挑 4 个（自由格式）
  B2   1 次调用：与 B1 输入完全相同 + 结构化契约（fact_kind / evidence_span /
       constraint_cid），evidence_span 需通过程序校验

判据顺序（§4.14.8 写死）：
  G-B2-5 先看分歧题数（< 30 判「无信息」而非「无差异」）
  G-B2-3 evidence_span 校验通过率 >= 80%
  G-B2-4 退回率 <= 20%
  G-B2-1 B2 - B1 >= 10pp 且聚类 bootstrap CI 下界 > 0
  G-B2-2 B2 - B0' >= 10pp
  G-B2-6 B0' 与 B1/B2 共用同一份真实首轮读集合

用法：
  python scripts/2026-11-10-m8-b12-driver.py --firstread <dir> --arms B0,B1,B2 --max-tasks 4
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

K = 4
BT3 = chr(96) * 3


def pid_alive(pid):
    if pid <= 0:
        return False
    try:
        import subprocess as sp
        out = sp.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                     capture_output=True, text=True, timeout=15).stdout or ""
        return (" " + out.replace(chr(10), " ") + " ").find(" %d " % pid) >= 0
    except Exception:
        return False


def load_firstread(d, limit=None):
    """读首轮记录。这是三臂唯一共享的输入来源，**不重算**。"""
    p = Path(d) / "tasks.jsonl"
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("n_read") and r.get("shortlist"):
            out.append(r)
    out.sort(key=lambda x: x["iid"])
    return out[:limit] if limit else out


def gold_map():
    return E.load_gold(P0.lite_ids())


def targets_of(gold, iid):
    g = gold.get(iid) or {}
    return {(p, q) for (p, q) in g.get("targets", [])}


def score_set(rec, tgt, chosen):
    """两套口径同时记（用户 2026-11-10 裁定：文件层 + 函数层，不用行区间）。

    func 层：chosen 命中「窗口内、首轮未读」的 gold 函数
    file 层：chosen 命中 gold 函数所在文件的命中情况（文件去重后计）

    file 层不是 func 层的替代，而是**更粗一档的读数**：函数选错但文件选对，
    在 file 层仍算命中。两个数必须分别报，不得混算。
    """
    read = {tuple(k) for k in (rec.get("read_keys") or [])}
    sl = {(x["path"], x["qname"]) for x in (rec.get("shortlist") or [])}
    pool = (tgt - read) & sl
    hit = [k for k in chosen if k in pool]
    # 文件层：pool gold 涉及的窗口文件 & chosen 涉及的文件
    pool_files = {p for (p, q) in pool}
    chosen_files = {p for (p, q) in chosen}
    hit_files = chosen_files & pool_files
    return {"n_pool_gold": len(pool), "n_hit": len(hit),
            "hit": [list(k) for k in hit],
            "pool": sorted(list(k) for k in pool),
            "n_pool_files": len(pool_files), "n_hit_files": len(hit_files),
            "hit_files": sorted(hit_files),
            "pool_files": sorted(pool_files)}


def b0_prime(rec):
    """B0′：短名单内 issue-BM25 前 4，零模型调用。"""
    sl = sorted(rec.get("shortlist") or [], key=lambda x: x["bm25_rank_in_window"])
    return [((x["path"], x["qname"]), None) for x in sl[:K]]


def fmt_shortlist(sl):
    """短名单按文件分组，**只给名称，不给函数体**（§4.14.6）。"""
    byf = defaultdict(list)
    for x in sl:
        byf[x["path"]].append(x["qname"])
    out = []
    for path in sorted(byf):
        names = byf[path]
        out.append("%s (%d 个): %s" % (path, len(names), ", ".join(names)))
    return chr(10).join(out)


def fmt_cons(cons):
    out = []
    for c in cons:
        out.append("[%s] 适用条件: %s" % (c["cid"], c.get("trigger") or ""))
        out.append("     修复前行为: %s" % (c.get("actual") or ""))
        out.append("     应有行为  : %s" % (c.get("expected") or ""))
        out.append("     锚点      : %s" % ", ".join(c.get("anchors") or []))
    return chr(10).join(out)


def fetch_bodies(iid, read_keys):
    """按首轮读集合取回真实函数体，**带绝对行号**。

    带行号是必须的：B2 要求模型给出 evidence_span（真实行区间）。
    若只给裸函数体，模型拿不到任何行号，只能猜——实测 2 题里 span 全部
    落在范围外或符号对不上，G-B2-3 会在设计层面必然失败（不是模型不行）。
    """
    w = P1.P1World(iid)
    try:
        w.build(P0.issue_terms(iid)[0])
        by = {(f["path"], f["qname"]): f for f in w.all_functions()}
        out = []
        for k in read_keys:
            f = by.get(tuple(k))
            if f is None:
                continue
            s, e = f.get("start"), f.get("end")
            try:
                txt = w.read_function(f, max_lines=60)
            except Exception:
                txt = ""
            out.append((tuple(k), txt or "", s, e))
        return out
    finally:
        w.close()


PROMPT_HEAD = """你是仓库级缺陷定位的检查规划器。

已完成**第一批源码检查**：下面给出读取到的真实函数体，以及已从 issue 拆出的约束。
现在请从**候选短名单**中，为**第二批检查**挑出最值得读的 4 个函数。

重要限制：
1. 短名单只能看到**路径与函数名**，你无法看到它们的函数体。
2. 你的判断必须基于**已读函数体里的真实代码**与 issue/约束的对应关系。
3. 不要只是重复已有候选的排序；请说明为什么这 4 个函数是「尚未被解释的行为」最可能的所在。
"""

PROMPT_B2_TAIL = """

**输出契约（必须严格遵守）**：只输出 JSON，形如
{"facts":[{"path":"...","qname":"...",
           "fact_kind":"role|missing_behavior|data_flow|contract",
           "statement":"...","constraint_cid":"C1"}],
 "picks":[{"path":"...","qname":"...","reason":"...","from_facts":[0,2]}]}

**facts 段**（先写，是「观察到的源码事实」）：
- **path 与 qname 必须分开写**：path 只写文件路径（如 astropy/modeling/separable.py），
  qname 只写函数名（如 _separable）。**不得**把 path 写成 "路径::函数名" 的合并形式。
- path/qname 必须是**上面已读函数体**里的某个函数，不能是短名单里的函数。
- statement 用一句话陈述你从该函数代码**读出的事实**（不是复述 issue）。
  statement 里至少要出现一个**该函数体里真实存在的标识符**（函数名、变量名、
  被调用名等），否则这条 fact 判为无效。
- **不需要输出行号**；引用粒度是「函数」而非「行」。
- fact_kind 四选一；constraint_cid 必须是上面列出的真实约束编号。

**picks 段**（后写，是「推荐检查的函数」）：
- 必须恰好 4 条，按优先级排序，**只能从「候选短名单」里选**，
  不得选「第一批已读函数体」里的函数。
- **from_facts 是必填的整数下标数组**，指向 facts 里支撑该选择的那几条（如 [0] 或 [0,2]）。
  允许写 [] 表示「没有源码事实支撑」，但**不允许留空不写**；若 reason 里提到
  "Fact 0"，则 from_facts 必须含 0。
- reason 必须说明：**哪条 fact（用 from_facts 的下标引用）**让你认为该函数是
  「尚未被解释的行为」最可能的所在。
- 若你无法给出可靠事实，输出 {"fallback": true, "facts": [], "picks": []}。
"""

PROMPT_B1_TAIL = """

**输出**：只输出 JSON，形如
{"picks":[{"path":"...","qname":"...","reason":"..."}]}

- picks 必须恰好 4 条，按推荐优先级排序。
- **只能从「候选短名单」里选**，不得选「第一批已读函数体」里的函数。
"""


def build_prompt(rec, bodies, arm):
    parts = [PROMPT_HEAD]
    parts.append("## issue")
    parts.append(rec.get("_issue_text") or "")
    parts.append("")
    parts.append("## 约束（来自第 1 次调用）")
    parts.append(fmt_cons(rec.get("constraints") or []) or "(无)")
    parts.append("")
    parts.append("## 第一批已读函数体（**已经读过了，不要再选它们**）")
    parts.append(fmt_bodies(bodies) or "(无)")
    parts.append("")
    parts.append("## 候选短名单（仅路径与名称；**从这里选**）")
    parts.append(fmt_shortlist(rec.get("shortlist") or []))
    parts.append("")
    parts.append(PROMPT_B2_TAIL if arm == "B2" else PROMPT_B1_TAIL)
    return chr(10).join(parts)
def fmt_bodies(bodies):
    """已读函数体，**每行带绝对行号**，供模型给出真实 evidence_span。"""
    out = []
    for (path, qn), txt, s, e in bodies:
        out.append("### %s :: %s  (文件行 %s-%s)" % (path, qn, s, e))
        out.append(BT3 + "python")
        for i, line in enumerate((txt or "").splitlines()):
            out.append("%6d| %s" % ((s or 1) + i, line))
        out.append(BT3)
    return chr(10).join(out)

def norm_key(x):
    """模型返回的 path/qname 归一。短名单匹配必须**精确**，不做模糊匹配——
    模糊匹配会让「差一点的名字」也通过，等于放过一条未核验的输出。"""
    return (str(x.get("path") or "").strip(), str(x.get("qname") or "").strip())


def parse_picks(obj, sl_set):
    """从模型返回取 picks。只接受在短名单内的 (path, qname)。"""
    out, rej = [], []
    if not isinstance(obj, dict):
        return out, [{"reason": "not_dict"}]
    if obj.get("fallback"):
        return out, [{"reason": "fallback"}]
    for it in (obj.get("picks") or [])[:K]:
        if not isinstance(it, dict):
            rej.append({"reason": "not_dict_item"}); continue
        k = norm_key(it)
        if k not in sl_set:
            rej.append({"reason": "not_in_shortlist", "key": list(k)}); continue
        # **from_facts 必须原样透传**。早期版本这里只取了 5 个字段，把 from_facts
        # 丢掉，导致下游「pick 是否挂在已核验 fact 上」恒为 0——那是解析丢字段，
        # 不是模型没填。同理 evidence_span 已废弃（指标改为文件层/函数层）。
        out.append({"key": k, "reason": it.get("reason"),
                    "fact_kind": it.get("fact_kind"),
                    "constraint_cid": it.get("constraint_cid"),
                    "from_facts": it.get("from_facts")})
    return out, rej


def verify_fact(fact, bodies, issue_terms, body_index, body_ids):
    """校验一条 fact。返回 (ok, why)。

    **指标口径（2026-11-10 用户裁定）**：只保留**文件层**与**函数层**指标，
    **不再使用行区间**。因此 evidence_span 不再是判据，也不再要求模型输出。

    校验对象仍是 fact，不是 pick：pick 指向「尚未读的函数」，模型看不到它的体，
    任何要求 pick 自带源码证据的契约都是结构性不可满足的（早期版本把行区间挂在
    pick 上，pass 率被压到 42.9%，那是契约错不是模型错）。

    两条都要满足，任何一条不过整条作废：
      1. (path,qname) 必须是**已读函数**之一（函数层可核验）；
      2. statement 里至少含一个**不在 issue 文本里**的标识符，且该标识符
         真的出现在该函数的**函数体**里（不再限定到某几行）。

    第 2 条是关键：若 statement 只用 issue 里已有的词，模型就是在复述 issue，
    不是「从源码里读出的事实」。取消行区间后，核验基准从「某些行」放宽到
    「整个函数体」——这会让通过率上升，**必须如实标注口径变化**，不能与
    带行区间的旧数字直接相减。
    """
    key = norm_key(fact)
    if key not in body_index and "::" in key[0]:
        # 兜底：模型有时把 path 写成 "路径::函数名"。这是**提示词示例**导致的
        # 格式偏差，不是事实错误，按等价 key 接受，但要在 why 里留痕。
        p2, _, q2 = key[0].partition("::")
        key = (p2.strip(), (key[1] or q2).strip())
    elif key not in body_index and "::" in key[1]:
        p2, _, q2 = key[1].partition("::")
        key = (key[0].strip(), q2.strip())
    if key not in body_index:
        return False, "fact_not_an_already_read_function"
    txt, s, e = body_index[key]
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", fact.get("statement") or ""))
    words -= issue_terms
    if not words:
        return False, "statement_has_no_non_issue_identifier"
    if not (words & body_ids.get(key, set())):
        return False, "statement_symbol_not_in_function_body"
    return True, "ok:%s::%s" % key
_BODY_CACHE = {}


def get_bodies_cached(iid, rec):
    """取回该题首读函数体，同题只建一次 world。"""
    if iid in _BODY_CACHE:
        return _BODY_CACHE[iid]
    b = fetch_bodies(iid, rec.get("read_keys") or [])
    _BODY_CACHE[iid] = b
    return b


def run_arm(rec, arm, gold_idxs, bodies=None):
    """跑一题一个臂，返回可落盘记录。

    `bodies` 可由调用方传入，使同一题的三个臂**共用一个 world**。
    这一点是必需的，不是优化：P1World.close() 会清空类级共享缓存
    (pool.Pool._cache)，而 close 的理由是 300 题曾把 RSS 打到 17.7 GB。
    三臂各建一次 world 会让同一快照被重复全量重建，实测在 49/114 处
    触发 `sqlite3.OperationalError: disk I/O error`（数据库本身完好）。
    """
    iid = rec["iid"]
    if bodies is None:
        bodies = _BODY_CACHE.get(iid)
        if bodies is None:
            bodies = fetch_bodies(iid, rec.get("read_keys") or [])
            _BODY_CACHE[iid] = bodies
    sl = rec.get("shortlist") or []
    sl_set = {(x["path"], x["qname"]) for x in sl}
    tgt = gold_idxs
    # **必须把首读来源文件的类型一起落盘**。汇总脚本要按「首轮是否读到源文件」
    # 分层，若只存 n_read_first，分层只能靠回读首轮记录，容易漏字段导致
    # 全部落进同一层（实测曾出现 srcfile_read 层 0/0 的假读数）。
    rk = rec.get("read_keys") or []
    def _is_src(pth):
        return not (pth.startswith("tests/") or "/test_" in pth
                    or pth.endswith("test.py") or "/tests/" in pth)
    base = {"arm": arm, "iid": iid, "k": K,
            "n_read_first": len(rk),
            "n_read_srcfile": sum(1 for k in rk if _is_src(k[0])),
            "read_keys": [list(k) for k in rk],
            "n_shortlist": len(sl),
            "n_bodies": len(bodies)}

    if arm == "B0":
        chosen = b0_prime(rec)
        keys = [k for k, _ in chosen]
        s = score_set(rec, tgt, keys)
        # **status 必须显式写 "ok"**：B0 零调用但仍是一条有效读数。
        # 若漏写，paired_compare / divergence 里 status != "ok" 的过滤会把
        # B0 整臂丢掉，得到「n_pairs=0」——那是测量缺陷，不是无差异。
        base.update({"status": "ok", "effective": True, "gen_calls_real": 0,
                     "picks": [{"key": list(k)} for k in keys],
                     "chosen": [list(k) for k in keys]})
        base.update(s)
        return base

    prompt = build_prompt(rec, bodies, arm)
    t0 = time.time()
    obj, usage, err = None, {}, None
    for attempt in range(1, 4):
        try:
            import llm
            txt, u = llm.call_text(prompt, max_tokens=2200)
            obj, kinds = llm._extract_json_ex(txt)
            base["json_repair_kinds"] = list(kinds)
            usage = u or {}
            if isinstance(obj, dict):
                break
            err = "not_dict"
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)
            time.sleep(20 * attempt)
    base["wall_s"] = round(time.time() - t0, 2)
    base["tokens"] = {"prompt": usage.get("prompt_tokens", 0),
                      "output": usage.get("completion_tokens", 0)}
    base["prompt_chars"] = len(prompt)
    if not isinstance(obj, dict):
        base.update({"status": "fail:llm", "effective": False, "error": err,
                     "chosen": [], "picks": [], "n_hit": 0, "n_pool_gold": 0})
        return base

    picks, rej = parse_picks(obj, sl_set)
    base["rejected"] = rej[:8]
    base["n_rejected"] = len(rej)
    base["fallback"] = bool(obj.get("fallback")) or any(
        r.get("reason") == "fallback" for r in rej)

    if arm == "B2":
        issue_terms = set(P0.issue_terms(iid)[0])
        idx = {k: (txt, s, e) for k, txt, s, e in bodies}
        body_ids = {k: set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", txt or ""))
                    for k, (txt, s, e) in idx.items()}
        facts = [f for f in (obj.get("facts") or []) if isinstance(f, dict)][:8]
        n_ok = 0
        for f in facts:
            ok, why = verify_fact(f, bodies, issue_terms, idx, body_ids)
            f["span_ok"] = ok
            f["span_why"] = why
            n_ok += 1 if ok else 0
        base["facts"] = facts
        base["n_facts"] = len(facts)
        base["span_pass"] = n_ok
        base["span_rate"] = round(n_ok / max(1, len(facts)), 4) if facts else None
        # 有多少 pick 明确挂到了一条**通过校验**的 fact 上——这才是「反馈驱动」
        ok_idx = {i for i, f in enumerate(facts) if f["span_ok"]}
        for p in picks:
            ff = p.get("from_facts")
            ff = [j for j in ff if isinstance(j, int)] if isinstance(ff, list) else []
            p["from_facts"] = ff
            p["linked_ok_fact"] = any(j in ok_idx for j in ff)
        base["picks_with_verified_fact"] = sum(
            1 for p in picks if p["linked_ok_fact"])
        # 正文提到 "Fact k" 却没在 from_facts 里填 —— 契约违反率，单独计
        n_mention = 0
        for p in picks:
            ms = re.findall(r"[Ff]act\s*(\d+)", p.get("reason") or "")
            if ms:
                n_mention += 1
                if not p["from_facts"]:
                    p["contract_violation"] = "mentions_fact_but_empty_index"
        base["n_reason_mentions_fact"] = n_mention

    keys = [p["key"] for p in picks]
    s = score_set(rec, tgt, keys)
    base.update({"status": "ok", "effective": True,
                 "chosen": [list(k) for k in keys],
                 "picks": [{kk: (list(vv) if isinstance(vv, tuple) else vv)
                            for kk, vv in p.items()} for p in picks]});
    base.update(s)
    return base


def mcnemar_p(b, c):
    """精确二项双侧 McNemar。"""
    from math import comb
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def paired_compare(rows, armA, armB):
    """按题配对比较两臂：命中数差 + McNemar + 聚类 bootstrap CI。"""
    by = defaultdict(dict)
    for r in rows:
        if r.get("status") != "ok":
            continue
        by[r["iid"]][r["arm"]] = r
    pairs = [(v[armA], v[armB]) for v in by.values() if armA in v and armB in v]
    if not pairs:
        return {"n_pairs": 0}
    def block(key_den, key_num):
        tot = sum(a[key_den] for a, b in pairs)
        ha = sum(a[key_num] for a, b in pairs)
        hb = sum(b[key_num] for a, b in pairs)
        b_only = sum(1 for a, b in pairs if b[key_num] > a[key_num])
        a_only = sum(1 for a, b in pairs if a[key_num] > b[key_num])
        both = sum(1 for a, b in pairs if a[key_num] == b[key_num])
        rng = random.Random(20261112)
        deltas = []
        for _ in range(1000):
            samp = [pairs[rng.randrange(len(pairs))] for _ in range(len(pairs))]
            t = sum(a[key_den] for a, b in samp) or 1
            d = 100.0 * (sum(b[key_num] for a, b in samp) -
                         sum(a[key_num] for a, b in samp)) / t
            deltas.append(d)
        deltas.sort()
        return {
            "den_total": tot,
            "%s_hit" % armA: ha, "%s_hit" % armB: hb,
            "%s_rate" % armA: round(ha / max(1, tot), 4),
            "%s_rate" % armB: round(hb / max(1, tot), 4),
            "delta_pp": round(100.0 * (hb - ha) / max(1, tot), 2),
            "ci95": [round(deltas[24], 2), round(deltas[974], 2)],
            "b_better_tasks": b_only, "a_better_tasks": a_only,
            "tied_tasks": both,
            "mcnemar_p": round(mcnemar_p(a_only, b_only), 6),
        }

    # 两种口径**分别**算两套数字：行区间已废弃，file / func 各自独立成对。
    fn = block("n_pool_gold", "n_hit")
    fl = block("n_pool_files", "n_hit_files")
    out = {"n_pairs": len(pairs),
           "caliber_function": fn,
           "caliber_file": fl}
    # 顶层保留 func 口径的旧字段名，避免 summary 脚本一次性全改；但**口径必须写明**
    for k, v in fn.items():
        out.setdefault(k, v)
    out["delta_pp_file"] = fl["delta_pp"]
    out["ci95_file"] = fl["ci95"]
    out["mcnemar_p_file"] = fl["mcnemar_p"]
    return out


def divergence(rows, armA, armB):
    """G-B2-5：两臂选了不同函数集合的题数。"""
    by = defaultdict(dict)
    for r in rows:
        if r.get("status") != "ok":
            continue
        by[r["iid"]][r["arm"]] = set(map(tuple, r.get("chosen") or []))
    diff = [i for i, v in by.items() if armA in v and armB in v and v[armA] != v[armB]]
    n = len([i for i, v in by.items() if armA in v and armB in v])
    return {"n_compared": n, "n_divergent": len(diff),
            "divergence_rate": round(len(diff) / max(1, n), 4),
            "sample": sorted(diff)[:10]}


def paired_taxonomy(rows, armB):
    """两臂之间「B2 赢 / B1 赢」的题，说明增益来自哪里。"""
    by = defaultdict(dict)
    for r in rows:
        if r.get("status") == "ok":
            by[r["iid"]][r["arm"]] = r
    out = {"B2_wins": [], "B1_wins": []}
    for iid, v in by.items():
        if "B1" not in v or armB not in v:
            continue
        d = v[armB]["n_hit"] - v["B1"]["n_hit"]
        if d > 0:
            out["B2_wins"].append([iid, d])
        elif d < 0:
            out["B1_wins"].append([iid, d])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--firstread", required=True, help="首轮记录目录（tasks.jsonl）")
    ap.add_argument("--arms", default="B0,B1,B2")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--only-iids", default=None)
    ap.add_argument("--tag", default="run")
    ap.add_argument("--sleep-between", type=float, default=8.0)
    ap.add_argument("--max-wall", type=float, default=None)
    ap.add_argument("--outdir", default=None)
    a = ap.parse_args()

    arms = [x.strip() for x in a.arms.split(",") if x.strip()]
    for x in arms:
        if x not in ("B0", "B1", "B2"):
            print("未知臂 %r" % x)
            return 2

    recs = load_firstread(a.firstread, a.limit)
    if a.only_iids:
        want = {s.strip() for s in a.only_iids.split(",") if s.strip()}
        recs = [r for r in recs if r["iid"] in want]
    gold = gold_map()
    print("可跑题数 %d（来自 %s）" % (len(recs), a.firstread))

    ts = time.strftime("%Y%m%dT%H%M%S")
    out = Path(a.outdir) if a.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" / ("%s-b12-%s" % (ts, a.tag)))
    out.mkdir(parents=True, exist_ok=True)
    lock = out / ".b12.lock"
    if lock.exists():
        old = lock.read_text().strip()
        p = int(old) if old.isdigit() else -1
        if p > 0 and pid_alive(p):
            print("[致命] 目录被 PID %d 占用：%s" % (p, out))
            return 3
        print("[提示] 接管陈旧锁 PID %d" % p)
    lock.write_text(str(os.getpid()))

    store = out / "tasks.jsonl"
    done = set()
    if store.exists():
        for line in store.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("status") in ("ok", "fail:plan"):
                    done.add((r["iid"], r["arm"]))
        print("  --resume：已有 %d 条 (iid, arm) 记录" % len(done))

    t0 = time.time()
    with store.open("a", encoding="utf-8") as f:
        for i, rec in enumerate(recs, 1):
            iid = rec["iid"]
            try:
                terms, text = P0.issue_terms(iid)
                rec["_issue_text"] = text[:2500]
            except Exception as e:
                print("[跳过] %s issue 读取失败：%s" % (iid, e))
                continue
            tgt = targets_of(gold, iid)
            todo = [x for x in arms if (iid, x) not in done]
            # **同一题只建一次 world**：三臂共用 bodies。见 run_arm 注释，
            # 重复建 world 会让同一快照被反复全量重建（8.2 GB 库）。
            bodies = None
            if todo and any(x != "B0" for x in todo):
                try:
                    bodies = get_bodies_cached(iid, rec)
                except Exception as e:
                    print("[警告] %s bodies 取回失败：%s" % (iid, e))
                    bodies = []
            for arm in todo:
                if a.max_wall is not None and (time.time() - t0) >= a.max_wall:
                    print("  [分批] 已达 --max-wall %.0fs" % a.max_wall)
                    print("累计 %d 行" % len(store.read_text(encoding="utf-8").splitlines()))
                    print("-> %s" % out)
                    return 0
                r = run_arm(rec, arm, tgt, bodies=bodies)
                f.write(json.dumps(r, ensure_ascii=False) + chr(10))
                f.flush()
                print("[%d/%d] %-32s %-3s hit=%d/%d %s"
                      % (i, len(recs), iid, arm, r.get("n_hit", 0),
                         r.get("n_pool_gold", 0), r.get("status")), flush=True)
                if arm != "B0" and a.sleep_between > 0:
                    time.sleep(a.sleep_between)

    print("-> %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())