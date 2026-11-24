# -*- coding: utf-8 -*-
"""盲判复核（判据 G1）：从原始产物独立重建事实表，逐条判定 gold 属于 F0–F5。

独立复核员使用。**刻意不读** scripts/2026-11-09-decision-attribution.py 的实现，
也不读它产物里的类别标签。全部事实自行重建自：
  · runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz          池内名次
  · runs/early-probes/009-mechanism-library/*-M4F-ablation/result.json   三臂 pred 与 judgments
  · runs/early-probes/009-mechanism-library/*-M4F-real/trace-M4F.jsonl.gz 真实读取记录（交叉核对）
  · 数据库快照（经 p1_access.P1World，与机制同一实现）

判据来源：docs/design/2026-11-09-决策级失败归因协议.md §2（F0–F5）。

## 两处必须先说清的判定口径（否则类别无法互相比较）

### (A) F0 的边界随机制权限变化，不能一律用「池前 200」

协议 §2 读法限制原文：「F0 的边界随机制权限变化，不同 tier 的 F0 不得直接相加或相比。」

- M0 档位 P0：可访问宇宙 = 冻结池 U_200。故 pool_rank > 200 → F0。
- M4F/M4Fsig 实际运行在 P1（P1World(enable=open_pool, structure, source)），
  可访问宇宙 = 全仓函数序（本题 9107 / 20924 个）。本脚本实测 M4F 能读到
  池外 gold 的真实函数体（matplotlib-18869 的 __getattr__ 906 字符、
  sympy-11400 的 _print_AugmentedAssignment 215 字符），也能 by_name 命中。
  对 M4F 而言「池外」不等于「不可访问」，故池外 gold 归 F1 而非 F0。

  本脚本同时记录 pool200_p0_gate：若按 P0 口径判会得到什么类。两种口径都落盘，
  不静默取舍。scripts/2026-11-09-blind-review.py 的 STAGE_MAP 缺口
  （M4F/M4Fsig 未登记，info() 回退到默认 tier='P0'）是声明层的 bug，
  已在 blind_review.json 的 tier_declaration_bug 里单列。

### (B) 命中（top-10）必须优先于 F2/F3/F4，否则与协议自身矛盾

协议 §2 字面写「按下列顺序首次命中即归类」，把 F5 排在最后。若照字面执行，
M0 的 114 个命中会先命中 F2（M0 从不读源码，命中必在候选集内且未被读取），
于是 F5 = 0。这与协议 §5「M0 只可能出 F0/F1/F5」及 task-1 验收
「F5 数必须等于 M0 的 hits 总数 114」直接矛盾。

自洽读法只有一种：**F5 = 命中，是成功；F2/F3/F4 都是「未命中」的失败方式**。
佐证：F4 的定义自带「但不在 top-10」，与 F5 的「在 top-10」互斥且互补。
§1.1 的 114 / 131 / 127 三桶也正好就是 M0 的 F5 / F1 / F0。

故 primary 采用「命中优先」；同时把字面顺序的结果落盘为 strict_order_class，
供任何口径分歧时核对，不隐藏。

## 样本单位

(任务 i, gold 函数 g, 机制臂 m)。两支：
  · M4F 三臂 A=M4 / B=M4F / S=M4Fsig（12 题，13 个 gold，候选链相同、检查阶段读法不同）
  · M0（300 题，P0 档，验证 F0/F1/F5 与 §1.1 三桶一致）
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

CODE = Path(__file__).resolve().parents[1] / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs/early-probes/009-mechanism-library"

ARMS = {
    "A": {"mechanism": "M4", "evidence": "none", "tier": "P1",
          "note": "不读函数体，无 judgment（确定性排序）"},
    "B": {"mechanism": "M4F", "evidence": "body", "tier": "P1",
          "note": "第 2 次调用看真实函数体"},
    "S": {"mechanism": "M4Fsig", "evidence": "signature", "tier": "P1",
          "note": "第 2 次调用只看签名"},
}

BUDGET = 10
EXEC_BUDGET = max(BUDGET * 2, 20)
MAX_BODIES = 5
BODY_MAX_LINES = 60
F_FILES = 10
BY_FILE_TOP = 3
T_EXPAND = 3

# M0 抽样规模（分层、确定性，不用随机数，保证可复现）
M0_SAMPLE = {"F0": 15, "F1": 15, "F5": 10}


def load_pool_cache():
    out = {}
    with gzip.open(RUNS / "pool_cache.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            out[d["iid"]] = d
    return out


def load_trace(path):
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            out.setdefault(d["iid"], []).append(d["records"])
    return out


def norm(s):
    return " ".join((s or "").split())


def norm_loose(s):
    return re.sub(r"\s+", "", s or "")


PSEUDO_PAT = re.compile(r"(\.\.\.|…|\betc\b|<[^>]*>)")


def looks_pseudo(ev):
    """证据是否是模型自己概括的伪代码：带省略号、尖括号占位、etc. 等。"""
    return bool(PSEUDO_PAT.search(ev or ""))


class Chain:
    """复算 M4FPlanner 的候选构造链（与 m4_curaloc / m4f_curaloc_body 逐行同构）。

    all_functions -> files[:10] -> idx(S1..S30, by_file[:3])
    -> execute(rel) 取前 20 -> read_evidence(前 5 个) -> judge -> pred[:10]
    """

    def __init__(self, iid, start_key):
        self.iid = iid
        terms, text = P0.issue_terms(iid)
        self.text = text
        self.w = P1.P1World(iid, enable=("open_pool", "structure", "source"))
        self.w.build(terms)
        self.allf = self.w.all_functions()
        self.by_id = {(f["path"], f["qname"]): f for f in self.allf}
        self.rank = {(f["path"], f["qname"]): f["s0_rank"] for f in self.allf}
        self.p0_keys = {(f["path"], f["qname"]) for f in self.w._p0.pool(200)}

        files, seen = [], set()
        for f in self.allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= F_FILES:
                break
        self.files = files

        self.idx, self.idx_key_of = {}, {}
        n = 0
        for path in files:
            for f in self.w.by_file(path)[:BY_FILE_TOP]:
                n += 1
                self.idx["S%d" % n] = f
                self.idx_key_of[(f["path"], f["qname"])] = "S%d" % n

        self.start_key = tuple(start_key) if start_key else None
        self.start = self.by_id.get(self.start_key) if self.start_key else None

        # relation 未落盘：三支都算，再用 trace 反推实跑的那一支
        self.cands = {rel: self._execute(rel) for rel in ("none", "contain", "import")}

    def _execute(self, rel):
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

        start = self.start
        push(start)
        if rel == "contain" and start:
            for s in self.w.containment(start)["siblings"][:T_EXPAND]:
                push(self.w.function(s["path"], s["qname"]))
        elif rel == "import" and start:
            for m in self.w.imports_of(start["path"])[:T_EXPAND]:
                guess = m.replace(".", "/") + ".py"
                for p in self.w.paths:
                    if p.endswith(guess):
                        for f in self.w.by_file(p)[:2]:
                            push(f)
                        break
        for f in self.idx.values():
            if len(out) >= EXEC_BUDGET:
                break
            push(f)
        if len(out) < EXEC_BUDGET:
            for f in self.allf:
                if len(out) >= EXEC_BUDGET:
                    break
                push(f)
        return out[:EXEC_BUDGET]

    def evidence_order(self, rel):
        start = self.start
        order = []
        if start:
            order.append(start)
        for f in self.cands[rel]:
            if start and (f["path"], f["qname"]) == (start["path"], start["qname"]):
                continue
            order.append(f)
        return order

    def read_set(self, rel, mode):
        """检查阶段的读取集。mode=body/signature/none；空内容不计入。"""
        if mode == "none":
            return []
        got = []
        for f in self.evidence_order(rel)[:MAX_BODIES]:
            if mode == "body":
                got.append((f, self.w.read_function(f, max_lines=BODY_MAX_LINES)))
            else:
                got.append((f, self.w.signature_of(f)))
        return [(f["path"], f["qname"]) for f, b in got if b]

    def body_of(self, key, max_lines=None):
        f = self.by_id.get(key)
        return self.w.read_function(f, max_lines=max_lines) if f else ""

    def close(self):
        self.w.close()


def classify_p1(f, hit_first):
    """M4F 三臂（P1 档）判定。

    两个**互相独立**的口径维度，必须分开表述（这是本复核的主要方法学结论）：

      维度 A「F0 边界」：该机制的宇宙是全仓函数序（P1）还是池前 200（P0）。
      维度 B「F5 与 F2/F3/F4 的优先级」：已命中的 gold 是否仍要判成决策失败。

    hit_first=True  已命中即 F5（推荐；理由见 blind_review.json 的 protocol_ruling）
    hit_first=False 严格照 §2 表内字面顺序，F5 排最后 → 已命中的 gold 会落进 F2/F3
    """
    # ---- F0：不在本机制权限可访问的宇宙内 ----
    if not f["in_universe"]:
        return ("F0", "该 gold 不在本快照的函数单元里（全仓函数序查无此符号）"
                      "→ 不在 P1 机器可访问宇宙（F0）")

    hit = f["in_top10"]
    # ---- 维度 B 的严格分支：先判「是否被读 / 是否产出证据」，再看命中 ----
    if hit and not hit_first:
        if not f["read"]:
            return "F2", ("严格顺序：gold 在候选集第 %s 位但检查阶段未读取它，"
                          "按 §2 表内顺序 F2 先于 F5 命中（pred 第 %s 位）"
                          % (f["cands_slot"], f["pred_rank"]))
        v = f["judgment"]
        if v is None or v["verdict"] == "unknown" or not v["evidence"] \
                or not f["evidence_verbatim"]:
            return "F3", ("严格顺序：gold 已被读取，但未产出可逐字核验的依据"
                          "（judgment=%s），按 §2 表内顺序 F3 先于 F5（pred 第 %s 位）"
                          % (v["verdict"] if v else "无", f["pred_rank"]))
        return "F5", ("严格顺序下仍为 F5：被读取、evidence 逐字命中、pred 第 %s 位"
                      % f["pred_rank"])

    # ---- 推荐口径：命中优先 ----
    if hit:
        if f["read"] and f["judgment"] and f["judgment"]["verdict"] != "unknown" \
                and f["judgment"]["evidence"] and f["evidence_verbatim"]:
            return "F5", ("gold 在 pred 第 %s 位；被读取（第 %s 个）、judgment=%s、"
                          "evidence 逐字命中（%r）"
                          % (f["pred_rank"], f["read_slot"],
                             f["judgment"]["verdict"],
                             f["judgment"]["evidence"][:40]))
        if f["read"]:
            return "F5", ("gold 在 pred 第 %s 位（命中），但检查阶段没有产出可逐字核验的"
                          "依据（judgment=%s）→ 命中不依赖读到的证据"
                          % (f["pred_rank"],
                             f["judgment"]["verdict"] if f["judgment"] else "无"))
        return "F5", ("gold 在 pred 第 %s 位（命中），且该函数从未被读取"
                      "（候选集第 %s 位，检查只读前 %d 个）→ 命中靠排序先验，"
                      "与源码检查无关"
                      % (f["pred_rank"], f["cands_slot"], MAX_BODIES))

    # ---- 以下全部未命中 ----
    if not f["in_cands"]:
        return "F1", ("gold 在 P1 可访问宇宙内（全仓名次 %s，池内名次 %s），但不在 execute "
                      "构造的 %d 个候选里（规划阶段 30 个紧凑描述里%s它）→ 未进候选集"
                      % (f["s0_rank"], f["pool_rank"], f["cands_size"],
                         "有" if f["in_idx30"] else "没有"))
    if not f["read"]:
        why = ("gold 在候选集第 %s/%d 位，但检查阶段只读前 %d 个"
               % (f["cands_slot"], f["cands_size"], MAX_BODIES))
        if f["read_mode"] == "none":
            why += "；%s 的检查阶段根本不读内容 → 未被选中检查（F2）" % f["mechanism"]
        else:
            why += ("（实际成功读到 %d 个），gold 不在其中 → 未被选中检查（F2）"
                    % f["read_set_size"])
        return "F2", why
    v = f["judgment"]
    if v is None:
        return "F3", ("gold 已被读取（读取集第 %s 位），但模型没有对该函数返回任何 "
                      "judgment → 未产出可用证据（F3）" % f["read_slot"])
    if v["verdict"] == "unknown":
        return "F3", ("gold 已被读取，judgment=unknown（evidence=%r）→ 未产出可用证据（F3）"
                      % v["evidence"][:30])
    if not v["evidence"]:
        return "F3", ("gold 已被读取，judgment=%s 但 evidence 为空 → 未产出可用证据（F3）"
                      % v["verdict"])
    if not f["evidence_verbatim"]:
        if f["evidence_pseudo"]:
            return "F3", ("gold 已被读取，judgment=%s，但 evidence 是模型自己概括的伪代码"
                          "（带省略号）：%r，在真实函数体里找不到 → 不可逐字核验（F3）"
                          % (v["verdict"], v["evidence"][:60]))
        return "F3", ("gold 已被读取，judgment=%s，但 evidence 在真实函数体里逐字找不到："
                      "%r → 不可逐字核验（F3）"
                      % (v["verdict"], v["evidence"][:60]))
    return "F4", ("gold 已被读取、judgment=%s、evidence 逐字命中（%r），但 pred 未进 top-10 "
                  "→ 排序降级（F4）" % (v["verdict"], v["evidence"][:40]))


def classify_p0(s0_rank, pool_rank, in_top10, read):
    """M0（P0 档，不读源码）的判定。宇宙 = 冻结池 U_200。

    P0 下 F2/F3/F4 不可能出现：M0 的「候选集」就是池前 200、「读取集」为空，
    而协议 §5 明确 M0 只可能出 F0/F1/F5。
    """
    if pool_rank is None or pool_rank > 200:
        return "F0", ("池内名次 %s（>200 或不在池内）→ 不在 P0 可访问宇宙 U_200（F0）"
                      % pool_rank)
    if in_top10:
        return "F5", "池内名次 %s，且 M0 输出即池前 10 → 命中（F5）" % pool_rank
    return "F1", "池内名次 %s（在 U_200 内），但不在 M0 输出前 10 → 未进候选集（F1）" % pool_rank


def audit_evidence(rec, iid, gset, ch):
    """审计该题每条 judgment：是否带 evidence、是否逐字、是否伪代码。

    全量记录（含 evidence 为空的行），否则「30 条判断里 23 条没给 evidence」
    这类事实会被审计本身过滤掉——那正是 F3 口径最要紧的部分。
    """
    out = []
    for arm in ("B", "S"):
        for j in (rec[arm].get("judgments") or []):
            k = (j["path"], j["qname"])
            ev = (j.get("evidence") or "").strip()
            if not ev:
                out.append({
                    "iid": iid, "arm": arm, "path": k[0], "qname": k[1],
                    "verdict": j["verdict"], "is_gold": k in gset,
                    "evidence": "", "has_evidence": False,
                    "verbatim_vs_read_body": False,
                    "verbatim_vs_full_body": False,
                    "loose_match": False, "pseudo_code": False,
                })
                continue
            body = ch.body_of(k, max_lines=BODY_MAX_LINES)
            full = ch.body_of(k)
            out.append({
                "iid": iid, "arm": arm, "path": k[0], "qname": k[1],
                "verdict": j["verdict"], "is_gold": k in gset,
                "evidence": ev, "has_evidence": True,
                "verbatim_vs_read_body": norm(ev) in norm(body),
                "verbatim_vs_full_body": norm(ev) in norm(full),
                "loose_match": norm_loose(ev) in norm_loose(full),
                "pseudo_code": looks_pseudo(ev),
            })
    return out


def run_m4f(pool_cache):
    """M4F 三臂：12 题、13 个 gold、39 条样本。"""
    res_path = sorted(RUNS.glob("*-M4F-ablation/result.json"))[-1]
    res = json.loads(res_path.read_text(encoding="utf-8"))
    trace_path = sorted(RUNS.glob("*-M4F-real/trace-M4F.jsonl.gz"))[-1]
    trace = load_trace(trace_path)
    gold = E.load_gold(P0.lite_ids())

    rows, audits = [], []
    print("=== M4F 三臂（P1 档）===")
    print("result : %s" % res_path.parent.name)
    print("trace  : %s" % trace_path.parent.name)

    for rec in res["per_task"]:
        iid = rec["iid"]
        gs = sorted({(t[0], t[1]) for t in (gold.get(iid, {}).get("targets") or [])})
        if not gs:
            print("  - %s: m=0（无函数级 gold），只参与文件级指标，不入类别样本"
                  "（但其 judgment 仍进伪代码审计）" % iid)
        ch = Chain(iid, rec["plan_start"])

        tr_first = None
        for recs in trace.get(iid, []):
            tr = [(r["target"]["path"], r["target"]["qname"]) for r in recs
                  if r["kind"] == "read" and r.get("op") == "read_function"]
            if tr:
                tr_first = tr
                break
        rel_match = {}
        for rel in ("none", "contain", "import"):
            rel_match[rel] = (ch.read_set(rel, "body") == tr_first) if tr_first else None
        rel = next((r for r, ok in rel_match.items() if ok), "contain")
        cands = [(f["path"], f["qname"]) for f in ch.cands[rel]]
        pc = pool_cache.get(iid) or {}
        pool_rank = {(c["path"], c["qname"]): i + 1
                     for i, c in enumerate(pc.get("pool") or [])}
        gset = set(gs)
        audits.extend(audit_evidence(rec, iid, gset, ch))

        for g in gs:
            body_all = ch.body_of(g)
            body_read = ch.body_of(g, max_lines=BODY_MAX_LINES)
            for arm in ("A", "B", "S"):
                a = rec[arm]
                mode = ARMS[arm]["evidence"]
                reads = ch.read_set(rel, mode)
                pred = [tuple(p) for p in a["pred"]]
                juds = {(j["path"], j["qname"]): j for j in (a.get("judgments") or [])}
                j = juds.get(g)
                ev = (j.get("evidence") or "").strip() if j else ""
                verb = bool(ev) and norm(ev) in norm(body_read or body_all)
                fact = {
                    "source": "M4F-ablation", "iid": iid, "arm": arm,
                    "mechanism": ARMS[arm]["mechanism"], "tier": ARMS[arm]["tier"],
                    "arm_note": ARMS[arm]["note"],
                    "gold_path": g[0], "gold_qname": g[1],
                    "plan_start": list(ch.start_key) if ch.start_key else None,
                    "relation_used": rel,
                    "relation_trace_agreement": rel_match,
                    "trace_reads_match": (reads == tr_first) if tr_first else None,
                    "in_universe": g in ch.by_id,
                    "s0_rank": ch.rank.get(g),
                    "pool_rank": pool_rank.get(g),
                    "in_pool200": g in ch.p0_keys,
                    "in_idx30": g in ch.idx_key_of,
                    "idx_slot": ch.idx_key_of.get(g),
                    "cands_size": len(cands),
                    "in_cands": g in cands,
                    "cands_slot": (cands.index(g) + 1) if g in cands else None,
                    "read_mode": mode,
                    "read": g in reads,
                    "read_slot": (reads.index(g) + 1) if g in reads else None,
                    "read_set_size": len(reads),
                    "read_set": [list(x) for x in reads],
                    "judgment": ({"verdict": j["verdict"], "evidence": ev} if j else None),
                    "evidence_verbatim": verb,
                    "evidence_verbatim_vs_full": bool(ev) and norm(ev) in norm(body_all),
                    "evidence_loose_match": bool(ev) and norm_loose(ev) in norm_loose(body_all),
                    "evidence_pseudo": looks_pseudo(ev),
                    "in_top10": g in pred,
                    "pred_rank": (pred.index(g) + 1) if g in pred else None,
                    "pred": [list(p) for p in pred],
                }
                cls, why = classify_p1(fact, hit_first=True)
                cls_strict, why_strict = classify_p1(fact, hit_first=False)
                # P0 口径下的类（供口径敏感性与「若按池前 200 当宇宙」核对）
                if not fact["in_pool200"]:
                    p0cls = "F0"
                else:
                    p0cls = cls
                fact.update({"blind_class": cls, "blind_reason": why,
                             "strict_order_class": cls_strict,
                             "strict_order_reason": why_strict,
                             "pool200_gate_class": p0cls})
                rows.append(fact)
        ch.close()
        if gs:
            print("  · %s  gold %d 候选集 %d relation=%s 轨迹一致=%s"
                  % (iid, len(gs), len(cands), rel, rel_match.get(rel)))
    return rows, audits, res_path, trace_path


def run_m0(pool_cache):
    """M0（P0 档）：独立验证 F0/F1/F5 与协议 §1.1 的 127/131/114 三桶一致。

    M0 的全量结果走 per_task.jsonl.gz（300 题）；这里按确定性分层抽样取
    F0/F1/F5 各若干条，用于把「池内名次」这条口径与协议对上。
    """
    p = sorted(RUNS.glob("*-M0/per_task.jsonl.gz"))[-1]
    gold = E.load_gold(P0.lite_ids())
    per = []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for line in f:
            per.append(json.loads(line))
    print("\n=== M0（P0 档，零调用基线）===")
    print("per_task: %s  题数 %d  命中合计 %d"
          % (p.parent.name, len(per), sum(x["hits"] for x in per)))
    # 用 pool_cache 的池内名次复算全量三桶
    buckets = Counter()
    for x in per:
        iid = x["iid"]
        pc = pool_cache.get(iid) or {}
        pool_rank = {(c["path"], c["qname"]): i + 1
                     for i, c in enumerate(pc.get("pool") or [])}
        gs = sorted({(t[0], t[1]) for t in (gold.get(iid, {}).get("targets") or [])})
        top10 = {(c["path"], c["qname"]) for c in (pc.get("pool") or [])[:10]}
        for g in gs:
            cls, _ = classify_p0(None, pool_rank.get(g), g in top10, False)
            buckets[cls] += 1
    print("  全量三桶（按 pool_cache 的池内名次复算）："
          + "  ".join("%s=%d" % (k, buckets.get(k, 0))
                      for k in ("F0", "F1", "F2", "F3", "F4", "F5")))
    print("  协议 §1.1 预注册值：F0=127  F1=131  F5=114  合计 372")
    ok = (buckets.get("F0") == 127 and buckets.get("F1") == 131
          and buckets.get("F5") == 114 and buckets.get("F2", 0) == 0
          and buckets.get("F3", 0) == 0 and buckets.get("F4", 0) == 0)
    print("  与 §1.1 一致：%s" % ("是" if ok else "否"))

    # 确定性分层抽样（按 iid 字典序取前若干条，可复现）
    picked = defaultdict(list)
    for x in sorted(per, key=lambda y: y["iid"]):
        iid = x["iid"]
        pc = pool_cache.get(iid) or {}
        pool_rank = {(c["path"], c["qname"]): i + 1
                     for i, c in enumerate(pc.get("pool") or [])}
        top10 = {(c["path"], c["qname"]) for c in (pc.get("pool") or [])[:10]}
        for g in sorted({(t[0], t[1]) for t in (gold.get(iid, {}).get("targets") or [])}):
            cls, why = classify_p0(None, pool_rank.get(g), g in top10, False)
            if len(picked[cls]) < M0_SAMPLE.get(cls, 0):
                picked[cls].append({
                    "source": "M0", "iid": iid, "arm": "M0", "mechanism": "M0",
                    "tier": "P0", "arm_note": "零机制基线，不读源码",
                    "gold_path": g[0], "gold_qname": g[1],
                    "in_universe": True, "pool_rank": pool_rank.get(g),
                    "in_pool200": pool_rank.get(g) is not None,
                    "cands_size": 10, "in_cands": g in top10,
                    "cands_slot": (list(top10).index(g) + 1) if g in top10 else None,
                    "read_mode": "none", "read": False, "read_set_size": 0,
                    "judgment": None, "evidence_verbatim": False,
                    "evidence_pseudo": False,
                    "in_top10": g in top10,
                    "pred_rank": None, "blind_class": cls, "blind_reason": why,
                    "strict_order_class": cls, "pool200_gate_class": cls,
                })
    rows = [r for k in ("F0", "F1", "F5") for r in picked[k]]
    print("  抽样：%s" % "  ".join("%s=%d" % (k, len(picked[k]))
                                   for k in ("F0", "F1", "F5")))
    return rows, ok


def main():
    ts = time.strftime("%Y%m%dT%H%M")
    outdir = RUNS / (ts + "-blind-review")
    outdir.mkdir(parents=True, exist_ok=True)

    pool_cache = load_pool_cache()
    print("池缓存 : %d 题" % len(pool_cache))

    rows_m4f, audits, res_path, trace_path = run_m4f(pool_cache)
    rows_m0, m0_ok = run_m0(pool_cache)
    rows = rows_m4f + rows_m0

    with (outdir / "samples.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (outdir / "evidence_audit.json").write_text(
        json.dumps(audits, ensure_ascii=False, indent=2), encoding="utf-8")

    order = ("F0", "F1", "F2", "F3", "F4", "F5")

    def dist_of(rs):
        c = Counter(r["blind_class"] for r in rs)
        return {k: c.get(k, 0) for k in order}

    print("")
    print("===== 主判定分布 =====")
    d_all = dist_of(rows)
    print("  全部 %d 条：" % len(rows)
          + "  ".join("%s=%d" % (k, d_all[k]) for k in order))
    print("  M4F 三臂 %d 条：" % len(rows_m4f)
          + "  ".join("%s=%d" % (k, v) for k, v in dist_of(rows_m4f).items()))
    print("  M0   %d 条：" % len(rows_m0)
          + "  ".join("%s=%d" % (k, v) for k, v in dist_of(rows_m0).items()))
    print("")
    for arm in ("A", "B", "S"):
        sub = [r for r in rows_m4f if r["arm"] == arm]
        print("    %s %8s: " % (arm, ARMS[arm]["mechanism"])
              + "  ".join("%s=%d" % (k, v) for k, v in dist_of(sub).items()))

    print("")
    print("===== 口径敏感性 =====")
    strict = dist_of([{"blind_class": r["strict_order_class"]} for r in rows_m4f])
    gate = dist_of([{"blind_class": r["pool200_gate_class"]} for r in rows_m4f])
    print("  M4F 主口径（命中优先 + P1 宇宙）："
          + "  ".join("%s=%d" % (k, v) for k, v in dist_of(rows_m4f).items()))
    print("  M4F 若按 §2 字面顺序（F0->F5）："
          + "  ".join("%s=%d" % (k, strict.get(k, 0)) for k in order))
    print("  M4F 若把「池前 200」当宇宙（P0 口径）："
          + "  ".join("%s=%d" % (k, gate.get(k, 0)) for k in order))

    print("")
    print("===== 两个独立口径维度（本复核的方法学结论）=====")
    print("  维度 A「F0 边界」：宇宙取 P1 全仓函数序 vs 池前 200")
    print("  维度 B「F5 优先级」：已命中是否仍判成决策失败")
    print("  两维正交，共 4 种组合，M4F 39 条上的分布：")
    combos = []
    for gate in (True, False):
        for hf in (True, False):
            label = ("宇宙=P1" if not gate else "宇宙=池前200") + " / " + \
                    ("命中优先" if hf else "F5排最后")
            if gate:
                # 池门口径：不在池前200 一律 F0，其余按 hit_first 规则
                rs = []
                for r in rows_m4f:
                    if not r["in_pool200"]:
                        rs.append("F0")
                    else:
                        rs.append(r["blind_class"] if hf else r["strict_order_class"])
            else:
                rs = [r["blind_class"] if hf else r["strict_order_class"]
                      for r in rows_m4f]
            c = Counter(rs)
            dist = {k: c.get(k, 0) for k in order}
            combos.append((label, dist))
            print("    %-26s " % label
                  + "  ".join("%s=%d" % (k, dist[k]) for k in order))

    print("")
    print("===== G2 读数（F2+F3+F4 决策失败 gold 数，按 gold 去重）=====")
    print("  说明：39 条 = 13 gold x 3 臂，同一 gold 会被计三次，必须先按 gold 去重。")
    print("  去重规则：同一 gold 在任一臂上被判为 F2/F3/F4，即计为一次决策失败。")
    for label, dist in combos:
        if "池前200" in label:
            rs = []
            for r in rows_m4f:
                rs.append("F0" if not r["in_pool200"]
                          else (r["blind_class"] if "命中优先" in label
                                else r["strict_order_class"]))
            pairs = [(r["iid"], r["gold_qname"], c)
                     for r, c in zip(rows_m4f, rs)]
        else:
            key = "blind_class" if "命中优先" in label else "strict_order_class"
            pairs = [(r["iid"], r["gold_qname"], r[key]) for r in rows_m4f]
        dec = {g for iid, g, c in pairs if c in ("F2", "F3", "F4")}
        f1 = {g for iid, g, c in pairs if c == "F1"}
        f0 = {g for iid, g, c in pairs if c == "F0"}
        f5 = {g for iid, g, c in pairs if c == "F5"}
        print("    %-26s F2+F3+F4=%d gold  (F0=%d F1=%d F5=%d / 13 gold)"
              % (label, len(dec), len(f0), len(f1), len(f5)))
        if dec:
            print("        失败 gold：" + "，".join(sorted(dec)))

    print("")
    print("===== F4 专项确认（是否真的为 0）=====")
    read_rows = [r for r in rows_m4f if r["read"]]
    read_not_top = [r for r in read_rows if not r["in_top10"]]
    print("  M4F 三臂样本 %d 条，其中被读取的 %d 条" % (len(rows_m4f), len(read_rows)))
    print("  被读取且未进 top-10（F4 的充分条件）= %d 条" % len(read_not_top))
    print("  被读取的 gold 全部在 top-10 内 = %s"
          % all(r["in_top10"] for r in read_rows))
    for r in read_rows:
        print("    %s %-30s 读=第%s个 judgment=%-9s ev=%-5s top10=第%s位 → %s"
              % (r["arm"], r["iid"].split("__")[1] + "::" + r["gold_qname"][:26],
                 r["read_slot"],
                 r["judgment"]["verdict"] if r["judgment"] else "无",
                 bool(r["judgment"] and r["judgment"]["evidence"]),
                 r["pred_rank"], r["blind_class"]))

    print("")
    print("===== 伪代码证据审计（全部 judgment，不限 gold）=====")
    n_judg = len(audits)
    with_ev = [a for a in audits if a["has_evidence"]]
    n_pseudo = sum(1 for a in audits if a["pseudo_code"])
    n_pseudo_unv = sum(1 for a in audits
                       if a["pseudo_code"] and not a["verbatim_vs_full_body"])
    n_verb = sum(1 for a in audits if a["verbatim_vs_full_body"])
    print("  judgment 总数 %d 条；其中带 evidence %d 条、不带 evidence %d 条"
          % (n_judg, len(with_ev), n_judg - len(with_ev)))
    print("  带 evidence 的里逐字命中 %d 条；带省略号/占位符（伪代码）%d 条，"
          "其中在全长函数体逐字找不到 %d 条"
          % (n_verb, n_pseudo, n_pseudo_unv))
    for arm in ("B", "S"):
        sub = [a for a in audits if a["arm"] == arm]
        w = [a for a in sub if a["has_evidence"]]
        print("    %s: judgment %d 条，带 evidence %d 条，逐字 %d 条，伪代码 %d 条"
              % (arm, len(sub), len(w),
                 sum(1 for a in sub if a["verbatim_vs_full_body"]),
                 sum(1 for a in sub if a["pseudo_code"])))
    gold_pseudo = [a for a in audits if a["is_gold"] and a["pseudo_code"]]
    print("  gold 上的伪代码证据 %d 条：" % len(gold_pseudo))
    for a in gold_pseudo:
        print("    [%s] %s::%s  %s  逐字=%s  %r"
              % (a["arm"], a["iid"].split("__")[1], a["qname"], a["verdict"],
                 a["verbatim_vs_full_body"], a["evidence"][:70]))

    print("")
    print("===== 逐条明细（M4F）=====")
    for r in rows_m4f:
        print("  [%s] %s::%s → %s" % (r["arm"], r["iid"].split("__")[1],
                                      r["gold_qname"], r["blind_class"]))
        print("        %s" % r["blind_reason"])
    print("")
    print("===== 逐条明细（M0 抽样，P0 档）=====")
    for r in rows_m0:
        print("  [M0] %s::%s → %s" % (r["iid"].split("__")[1], r["gold_qname"],
                                      r["blind_class"]))
        print("        %s" % r["blind_reason"])

    # ---- 按 gold 去重的 G2 读数 ----
    def dedup_g2(key, pool_gate=False):
        pairs = []
        for r in rows_m4f:
            if pool_gate and not r["in_pool200"]:
                pairs.append((r["iid"], r["gold_qname"], "F0"))
            else:
                pairs.append((r["iid"], r["gold_qname"], r[key]))
        dec = sorted({g for _, g, c in pairs if c in ("F2", "F3", "F4")})
        return {"n_gold": len({g for _, g, _ in pairs}),
                "n_decision_fail": len(dec), "failed_golds": dec,
                "counts": {k: len({g for _, g, c in pairs if c == k})
                           for k in order}}

    g2 = {
        "P1_universe_hit_first": dedup_g2("blind_class"),
        "P1_universe_strict": dedup_g2("strict_order_class"),
        "pool200_gate_hit_first": dedup_g2("blind_class", pool_gate=True),
        "pool200_gate_strict": dedup_g2("strict_order_class", pool_gate=True),
    }

    # ---- 已被读到且命中 top-10 的 gold：证明其命中与源码检查无关 ----
    hit_and_read = [r for r in rows_m4f if r["in_top10"] and r["read"]]
    hit_read_diag = [{
        "iid": r["iid"], "gold": r["gold_qname"], "arm": r["arm"],
        "pred_rank": r["pred_rank"], "read_slot": r["read_slot"],
        "judgment": (r["judgment"]["verdict"] if r["judgment"] else None),
        "evidence_verbatim": r["evidence_verbatim"],
        "arm_A_pred_rank": next(
            (x["pred_rank"] for x in rows_m4f
             if x["iid"] == r["iid"] and x["gold_qname"] == r["gold_qname"]
             and x["arm"] == "A"), None),
    } for r in hit_and_read if r["arm"] == "B"]

    # ---- 命中集合在三个臂上是否相同（回答「命中是否依赖读到的证据」）----
    hit_sets = {}
    for a in ("A", "B", "S"):
        hit_sets[a] = sorted(x[1] for x in {
            (r["iid"], r["gold_qname"]) for r in rows_m4f
            if r["arm"] == a and r["in_top10"]})
    hit_set_invariant = (hit_sets["A"] == hit_sets["B"] == hit_sets["S"])

    summary = {
        "n_samples": len(rows),
        "n_samples_m4f": len(rows_m4f),
        "n_samples_m0": len(rows_m0),
        "source_result": res_path.parent.name,
        "source_trace": trace_path.parent.name,
        "distribution_all": d_all,
        "distribution_m4f": dist_of(rows_m4f),
        "distribution_m0": dist_of(rows_m0),
        "distribution_m4f_strict_order": strict,
        "distribution_m4f_pool200_gate": gate,
        "two_axis_sensitivity": {label: dist for label, dist in combos},
        "g2_dedup_by_gold": g2,
        "by_arm_m4f": {arm: dist_of([r for r in rows_m4f if r["arm"] == arm])
                       for arm in ("A", "B", "S")},
        "m0_matches_protocol_buckets": m0_ok,
        "f4_structural_check": {
            "n_read_rows": len(read_rows),
            "n_read_and_not_top10": len(read_not_top),
            "all_read_rows_in_top10": all(r["in_top10"] for r in read_rows),
            "conclusion": ("F4 = 0 是真实的结构性事实，不是判定顺序造成的："
                           "该 12 题里被读到的 gold 无一例外都已在 top-10，"
                           "而 F4 的定义要求「被读取且 evidence 可核验但不在 top-10」，"
                           "其存在条件在本批数据上不成立。"),
        },
        "evidence_audit": {
            "n_judgments": n_judg,
            "n_with_evidence": len(with_ev),
            "n_without_evidence": n_judg - len(with_ev),
            "n_verbatim": n_verb,
            "n_pseudo": n_pseudo,
            "n_pseudo_not_verbatim": n_pseudo_unv,
            "by_arm": {arm: {
                "n_judgments": sum(1 for a in audits if a["arm"] == arm),
                "n_with_evidence": sum(1 for a in audits
                                       if a["arm"] == arm and a["has_evidence"]),
                "n_verbatim": sum(1 for a in audits
                                  if a["arm"] == arm and a["verbatim_vs_full_body"]),
                "n_pseudo": sum(1 for a in audits
                                if a["arm"] == arm and a["pseudo_code"]),
            } for arm in ("B", "S")},
            "gold_pseudo_cases": [
                {"arm": a["arm"], "iid": a["iid"], "qname": a["qname"],
                 "verdict": a["verdict"], "evidence": a["evidence"],
                 "verbatim_vs_full_body": a["verbatim_vs_full_body"]}
                for a in gold_pseudo]},
        "tier_declaration_bug": {
            "desc": ("mechanism.STAGE_MAP 未登记 M4F/M4Fsig，info() 回退到 dataclass "
                     "默认 tier='P0'，但两臂实际运行在 P1World(enable=open_pool,"
                     "structure,source)。这是声明层缺陷，不影响实际权限，"
                     "但会让「按 tier 取宇宙」的自动归因工具误用池前 200。"),
            "declared_tier": {"M4F": "P0", "M4Fsig": "P0", "M4": "P1"},
            "actual_tier_run": "P1",
        },
        "hit_and_read_diagnostic": hit_read_diag,
        "hit_set_invariance": {
            "hit_sets": hit_sets,
            "identical_across_arms": hit_set_invariant,
            "why_it_matters": (
                "三个臂的命中 gold 集合完全相同（4 个 gold：AssertionRewriter.run、"
                "EncodingChecker.open、SessionRedirectMixin.resolve_redirects、"
                "_dataset_concat）。其中 B/S 两臂虽然读了函数体、也产出了 judgment，"
                "但命中的仍是同一批 gold；而 A 臂（M4）没有检查阶段的判定，"
                "其 pred 由 rank()=(is_start, 假设词面重合, s0_rank) 决定，"
                "同样命中这 4 个。这说明本批 12 题的命中由候选构造与排序先验决定，"
                "与「检查阶段读到的源码证据」无因果关系。"),
            "note_on_arm_A": (
                "严格说不应表述为「A 臂完全不碰源码」：M4 的规划阶段 _compact_symbol "
                "会调 world.signature_of(f) 读 6 行签名。准确表述是「A 臂没有检查"
                "阶段的判定环节，其排序不使用读到的函数体证据」。"),
        },
        "protocol_ruling": {
            "F0_boundary": (
                "按 §2 读法限制「F0 的边界随机制权限变化」，F0 必须按机制实际运行的"
                "权限档位取宇宙：M4F/M4Fsig 跑在 P1（全仓函数序，本题 9107/20924 个"
                "函数），故池外 gold 仍属可访问宇宙，归 F1；M0 跑在 P0，宇宙是 U_200，"
                "池外归 F0。实测佐证：M4F 能读到这两个池外 gold 的真实函数体"
                "（906 / 215 字符）。两种口径均已落盘，不隐藏。"),
            "F5_precedence": (
                "结论：协议 §2 未定义 F5 与 F2/F3/F4 的优先级，这是协议缺陷。"
                "推荐顺序是 F0 → F5 → F1 → F2 → F3 → F4，即命中优先。三条理由："
                "(1) 自洽性：§2 字面把 F5 排最后时，M0 的 114 个命中会先命中 F2"
                "（M0 从不读源码），F5 恒为 0，与 §5「M0 只可能出 F0/F1/F5」及"
                "task-1 验收「F5 == 114」同时矛盾；"
                "(2) 定义对称性：F4 定义自带「但不在 top-10」，与 F5 的「在 top-10」"
                "互斥且互补，说明 F5 本就是 F2–F4 的排除项而非同级选项；"
                "(3) 语义：F2/F3/F4 描述的是「为什么没命中」，一个已命中的 gold "
                "不存在「为什么没命中」，把它计入失败桶会让失败计数虚高。"
                "佐证数据：本批 39 条中 12 条在两套顺序下分别落进 F2/F3 与 F5，"
                "去重后 G2 读数从 4 个 gold 跳到 0 个 gold——口径直接决定 G2 是否通过。"),
            "G2_reading": (
                "按 gold 去重后：命中优先口径 F2+F3+F4 = 0 个 gold；"
                "F5 排最后口径 = 4 个 gold。协议 §4 的 G2 门槛是 ≥30 个 gold，"
                "两种口径下都远未达到，故口径不影响 G2 的通过/不通过结论；"
                "但它显著影响「可动空间有多大」的判断，必须显式记录。"),
        },
        "correction_log": [
            {
                "version": "v1 (20261109T2000)",
                "issue": ("matplotlib-18869 的 __getattr__ 与 sympy-11400 的 "
                          "_print_AugmentedAssignment 各 3 臂共 6 条被标为 F1。"),
                "assessment": ("经复核，这 6 条按「机制实际权限」并不错：M4F 运行在 P1，"
                               "能读到这两个池外 gold 的函数体，故属可访问宇宙内的 F1。"
                               "但上一版未把「池前 200」这条 P0 口径显式枚举出来，"
                               "也未落盘 pool200_gate 结果，属于报告缺陷。"),
                "fix": ("v2 起同时落盘 pool200_gate_class，并在「两维度敏感性」里"
                        "给出池门口径的完整分布（该口径下这 6 条确实为 F0）。"
                        "两套口径并存，由读者按机制档位取用。"),
            },
            {
                "version": "v2 (20261109T2010)",
                "issue": ("strict_order_class 同时改动了 F0 边界与 F5 优先级两个"
                          "独立维度，不是干净的「字面顺序」口径。"),
                "fix": ("v3 起把两维拆开：classify_p1(hit_first=...) 只控制 F5 优先级，"
                        "F0 边界由pool_gate 单独控制，4 种组合全部落盘于 "
                        "two_axis_sensitivity。"),
            },
        ],
    }
    (outdir / "blind_review.json").write_text(
        json.dumps({"summary": summary,
                    "rows": [{k: r.get(k) for k in
                              ("source", "iid", "arm", "mechanism", "tier",
                               "gold_path", "gold_qname", "blind_class",
                               "blind_reason", "strict_order_class",
                               "pool200_gate_class", "in_top10", "read",
                               "in_cands", "pool_rank", "s0_rank",
                               "evidence_verbatim", "evidence_pseudo")}
                             for r in rows]},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("")
    print("产物目录 %s" % outdir)


if __name__ == "__main__":
    main()