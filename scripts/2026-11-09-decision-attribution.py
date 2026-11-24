"""零调用决策级归因：把 372 个 gold 逐个归到 F0–F5，并计算 §3.2 的同预算上界 SB。

依据（**只读，不得修改**）
--------------------------
docs/design/2026-11-09-决策级失败归因协议.md
  §2   F0–F5 五类失败（互斥，顺序即优先级）
  §3   第一版 SB 定义（结构性缺陷，原文保留）
  §3.2 修订后的 SB 定义（**本脚本按这一版实现**）
  §4   G1–G4 判据

两个机制各算一套
----------------
M0（零机制基线）：宇宙 = pool_cache 的 pool 前 200；不读源码、不读 trace、
  不构造候选集，只做「池内前 10 截断」。故只可能出 F0/F1/F5。

M4F（规划式检查，真实读函数体）：只有 12 题有产物。候选构造链**按
  m4_curaloc.py / m4f_curaloc_body.py 的真实代码复算**：
    F=10 文件（全仓函数序前 10 个不同文件的 path）
      -> by_file(path)[:3]                    m4_curaloc.py L114-L121
      -> execute(budget=max(10*2,20)=20)      m4_curaloc.py L154-L204
      -> read_evidence(max_bodies=5)          m4f_curaloc_body.py L65-L90
      -> judge 的 order -> 取前 10            m4f_curaloc_body.py L170-L252
  复算结果必须与落盘 trace 逐条一致，否则判失败（--strict-chain，默认开）。

  两处**不可复算、只能取产物**的量，如实标注：
    - judge 的 order 是模型输出 —— 零调用不可重放。故 F4/F5 判定直接用
      result.json 对应臂的 pred（落盘事实），不由复算产生。
    - plan.relation 与 plan.hypothesis 未落盘（m4f_ablation_run.py L86-L92
      只保存了 plan_start）。relation 由 trace 的读取序反推；hypothesis
      缺失使 SB 基线里的确定性排序退化为「起始符号优先 + s0_rank」，
      该退化只影响 SB 的排序基线，不影响 F0-F5（后者用 pred）。

三个臂都归因
------------
消融产物含三臂：B = M4F（函数体）、S = M4Fsig（仅签名）、A = M4（不读）。
三臂同题、同 gold 口径，故 per_gold.jsonl 里每臂各一行（13 x 3 = 39）。
主口径取 B 臂。

F1 必须再拆一层（本脚本最重要的产出之一）
---------------------------------------
F1 = 「在可访问宇宙内、但没进候选集」。这一桶混了两件性质完全不同的事：
  F1a  gold 在池前 200 内，却被**本实现的种子构造** by_file[:3] 排除
  F1b  gold 不在池前 200 内，是 P0 权限下的**容量**问题
F1a 是本实现的选择（[:3] 是 m4_curaloc.py L116 的硬编码字面量，不在
params 里，档案亦未记录 CuraLoc 有此设计）；F1b 是数据限制。
混在一起会把「配置选择」记成「方法性质」，那正是 §17.29 已经犯过一次的错。
F1a 内部再细分：文件根本没进 F=10 / 文件进了但被 [:3] 截掉。

为什么 M0 上 F1 与 F2 不可区分（必须写进任何引用本结果的报告）
------------------------------------------------------------
M0 没有「检查 / 读取」这一步，只有一级截断。「在宇宙内但没进输出」与
「在候选集内但没被选中」对它而言是同一件事。故协议 §1.1 表里池内名次
11-200 的 **131 个 gold 在 M0 上只能记 F1**。
把 131 读成「检查选择空间」会把容量问题错记成决策问题。
**F1 与 F2 的分离只能靠有源码检查步骤的 M4F。**

F5 与 F0-F4 的优先序（协议未写明，本脚本的取舍）
----------------------------------------------
协议 §2 写「按下列顺序首次命中即归类」，表序是 F0->...->F5。若按字面执行，
一个已进 top-10 的 gold 会被更早的条件先抓走，于是 **F5 不再等于 pred 命中数**。
M4F 实测：字面序 F5 = 0，而 pred 实际命中 4（未被读取的 gold 也可能被排进前 10）。
故本脚本**先判 F5（命中即成功）**，未命中的再按 F0->F4 首次命中归类。
两种口径都写进 per_gold.jsonl（gold_class / gold_class_literal）与 summary，
不隐藏。M0 上两种口径完全一致。

evidence 逐字核验是**下界**
---------------------------
口径沿用 experiments/009-mechanism-library/code/evidence_attribution.py：
把 evidence 与函数体都做 " ".join(split()) 归一后要求**整段子串命中**。
模型若把两处片段拼接、改写大小写、或插入省略号，都会被判「不可核验」。
故「不可核验」的计数是「至少这么多」，真实编造只会更少。这是**下界**，
不是点估计，引用时不得当作「编造率」。

关于 pool_cache 的一个硬限制（判据口径已修正）
--------------------------------------------
pool_cache 每题只存全仓函数序**前 200 个**函数的元数据，而
world.by_file(path) 返回该文件的**全部**函数。故**不能用 pool_cache 复算
by_file()[:3] 并要求全等**：某文件在池内不足 3 个函数时，cache 版取到更少。

因此「种子必须 12/12 一致」是**错的判据**，会误报失败。正确口径是
**按文件判定可校验性**：设该文件在池内 top-200 里有 c 个函数，
  - c >= 3 -> 该文件的 by_file[:3] 可从 cache 精确复算，**计入可校验并校验**
  - c <  3 -> cache 不完整，**跳过并计数**，不计入分母
这与「放宽成随便过」不同：可校验的必须全对，不可校验的如实报数。
所有需要 by_file 的地方（种子层、SB_F1）一律建真实 P1World，零模型调用。

产物
----
  per_gold.jsonl        M0 372 行 + M4F 三臂 39 行
  summary.json          计数 / F1a-F1b / 分层 / SB / 自检 / 协议异议
  verification.json     每项校验的分母、结论与不可校验清单
  seed_layer_300.json   300 题口径的 by_file[:3] 种子层留存

失败也落盘：任一项硬性自检不过，仍写出上述文件（status=failed，
failure_reason 写明），再以退出码 2 结束。不留空目录。

零模型调用：只读 data/、runs/、experiments/ 下的既有产物。

用法
----
    python scripts/2026-11-09-decision-attribution.py
    python scripts/2026-11-09-decision-attribution.py --help
    python scripts/2026-11-09-decision-attribution.py --read-budgets 1,2,3,5,10,20,50
    python scripts/2026-11-09-decision-attribution.py --no-seed-layer
    python scripts/2026-11-09-decision-attribution.py --outdir runs/early-probes/009-mechanism-library/20261109T2100-decision-attr
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E          # noqa: E402  唯一读 gold 的模块（GOLD_KEY="S1"）
import pool as P0             # noqa: E402
import p1_access as P1        # noqa: E402
import mechanism as M         # noqa: E402
import m4_curaloc             # noqa: F401,E402
import m4f_curaloc_body       # noqa: F401,E402
import m4f_ablation           # noqa: F401,E402

RUNS = ROOT / "runs/early-probes/009-mechanism-library"
POOL_CACHE = RUNS / "pool_cache.jsonl.gz"
ENABLE = ("open_pool", "structure", "source")

F0, F1, F2, F3, F4, F5 = "F0", "F1", "F2", "F3", "F4", "F5"
CLASSES = (F0, F1, F2, F3, F4, F5)
ARMS = {"B": "M4F", "S": "M4Fsig", "A": "M4"}
DEFAULT_READ_BUDGETS = (1, 2, 3, 5, 10, 20, 50)
SEED_K = 3           # m4_curaloc.py L116 的硬编码字面量
F_FILES = 10         # params["f_files"]


# ----------------------------------------------------------------- 工具
def norm(s):
    return " ".join((s or "").split())


def gold_pairs(entry):
    """按 evaluate.load_gold 的形状取出 [(path, qname), ...]。"""
    out = []
    for t in (entry.get("targets") or []):
        if isinstance(t, dict):
            out.append((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
        elif isinstance(t, (list, tuple)) and len(t) >= 2:
            out.append((t[0], t[1]))
    return out


def m_bucket(m):
    return "m=0(文件级)" if not m else ("m=1" if m == 1 else ("m=2" if m == 2 else "m>=3"))


def latest(folder, filename=""):
    hits = sorted(RUNS.glob(folder))
    if not hits:
        raise SystemExit("找不到产物 runs/early-probes/009-mechanism-library/" + folder)
    return hits[-1] / filename if filename else hits[-1]


def load_pool_cache():
    cache = {}
    with gzip.open(POOL_CACHE, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                cache[d["iid"]] = d
    return cache


def world_for(iid):
    """建真实 P1World（sqlite 只读，零模型调用）。调用方负责 close。"""
    terms, _ = P0.issue_terms(iid)
    w = P1.P1World(iid, enable=ENABLE)
    w.build(terms)
    return w


def f10_files(world, n_files=F_FILES):
    files, seen = [], set()
    for f in world.all_functions():
        if f["path"] not in seen:
            seen.add(f["path"])
            files.append(f["path"])
        if len(files) >= n_files:
            break
    return files


# ----------------------------------------------------------------- M0
def attribute_m0(gold, pool):
    """M0：宇宙 = 池内前 200；输出 = 池内前 10。

    M0 只有一级截断，没有独立的「候选集」与「读取集」两级，故把
    **候选集记为它的输出集**（前 10）——截断即选择。于是：
      F0  名次 >200 / 不在池            -> 127
      F1  池内名次 >10（未进输出）      -> 131   <- 含 M0 上不可分的那部分
      F5  池内名次 <=10                 -> 114
    F2/F3/F4 恒为 0，这是**定义性质**（M0 不读源码），不是测量结果。
    """
    rows = []
    for iid in sorted(gold):
        g = gold[iid]
        pairs = gold_pairs(g)
        if not pairs:
            continue                      # 6 题无函数级目标，只参与文件级指标
        rec = pool.get(iid)
        if rec is None:
            raise SystemExit("池缓存缺 " + iid)
        rank = {(c["path"], c["qname"]): c["s0_rank"] for c in rec["pool"]}
        for (p, q) in pairs:
            r = rank.get((p, q))
            in_out = r is not None and r <= 10
            cls = F5 if in_out else (F0 if r is None else F1)
            rows.append({
                "mech": "M0", "arm": "M0", "iid": iid, "path": p, "qname": q,
                "m": g["m"], "m_bucket": m_bucket(g["m"]),
                "gold_class": cls, "gold_class_literal": cls,
                "f1_subclass": ("F1b" if cls == F1 else None),
                "f1a_reason": None,
                "pool_rank": r,
                "in_pool_top200": r is not None,
                "in_universe": r is not None,
                "in_seeds": None,          # M0 无种子 / 候选构造
                "in_candidate": in_out,    # 见 docstring：截断即选择
                "in_read": None,           # M0 不读源码
                "judged": None, "verdict": None,
                "evidence_len": None, "evidence_verbatim": None,
                "in_top10": in_out,
                "file_in_f10": None,
                "in_file_rank": None, "n_in_file": None,
            })
    return rows


# ----------------------------------------------------------------- M4F 链
class M4FChain:
    """在一道题上复算 M4F 的候选构造链（确定性部分）。

    judge 的 order 是模型输出，零调用不可复算；F4/F5 判定直接取产物里的
    pred，故这里只需把「哪些函数进了候选集 / 被读到」算准。
    """

    def __init__(self, mech, world, start, f_files=F_FILES, k_per_file=SEED_K,
                 seeds_all=False, universe=False, relation=m4_curaloc.REL_CONTAIN):
        self.w, self.mech, self.start = world, mech, start
        self.allf = world.all_functions()
        self.files = f10_files(world, f_files)
        if universe:
            self.idx = [(f["path"], f["qname"]) for f in self.allf]
        elif seeds_all:
            self.idx = [(f["path"], f["qname"])
                        for p in self.files for f in world.by_file(p)]
        else:
            self.idx = [(f["path"], f["qname"])
                        for p in self.files for f in world.by_file(p)[:k_per_file]]
        self.relation = relation
        self.cands = self._execute(20)

    def _execute(self, budget):
        """复算 execute（m4_curaloc.py L154-L204），三个 relation 分支齐全。"""
        w, start = self.w, self.start
        acc, seen = [], set()

        def push(f):
            if not f:
                return
            k = (f["path"], f["qname"])
            if k in seen:
                return
            seen.add(k)
            acc.append(f)

        push(start)
        t_expand = self.mech.params["t_expand"]
        if self.relation == m4_curaloc.REL_CONTAIN and start:
            for s in w.containment(start)["siblings"][:t_expand]:
                push(w.function(s["path"], s["qname"]))
        elif self.relation == m4_curaloc.REL_IMPORT and start:
            for mod in w.imports_of(start["path"])[:t_expand]:
                guess = mod.replace(".", "/") + ".py"
                for p in w.paths:
                    if p.endswith(guess):
                        for f in w.by_file(p)[:2]:
                            push(f)
                        break
        for key in self.idx:
            if len(acc) >= budget:
                break
            push(w.function(*key))
        if len(acc) < budget:
            for f in w.all_functions():
                if len(acc) >= budget:
                    break
                push(f)
        return acc[:budget]

    def read_order(self, gold=None):
        """复算 read_evidence 的先后序（m4f_curaloc_body.py L65-L90）。"""
        order = []
        if self.start:
            order.append(self.start)
        for f in self.cands:
            if self.start and (f["path"], f["qname"]) == (self.start["path"],
                                                          self.start["qname"]):
                continue
            order.append(f)
        if gold is not None:              # SB_F2 起：读取选择换 oracle
            order = ([f for f in order if (f["path"], f["qname"]) in gold]
                     + [f for f in order if (f["path"], f["qname"]) not in gold])
        return order

    def read(self, k, gold=None, op="body"):
        """读 k 个。op=body 走 read_function（B 臂），op=sig 走 signature_of（S 臂）。"""
        out = []
        cap = self.mech.params["body_max_lines"]
        for f in self.read_order(gold)[:k]:
            got = (self.w.read_function(f, max_lines=cap) if op == "body"
                   else self.w.signature_of(f))
            if got:
                out.append(f)
        return out

    def keys(self, fs):
        return {(f["path"], f["qname"]) for f in fs}

    def rank(self, fs, budget=10):
        """沿用机制自身的确定性排序（m4_curaloc.py L207-L225）。

        hypothesis 未落盘 -> 词面重合项恒为 0，排序退化为「起始符号优先 + s0_rank」。
        该退化只影响 SB 的排序基线；F0-F5 用的是产物 pred，不受影响。
        """
        return self.mech.rank(self.w, self.plan_dict(), fs, budget=budget)

    def plan_dict(self):
        return {"start": self.start, "start_key": None,
                "relation": self.relation, "hypothesis": None}


def infer_relations(mech, world, start, trace_read, kmax):
    """从 trace 的读取序反推 plan.relation（产物未落盘该字段）。"""
    ok = []
    for rel in (m4_curaloc.REL_CONTAIN, m4_curaloc.REL_IMPORT,
                m4_curaloc.REL_NONE):
        ch = M4FChain(mech, world, start, relation=rel)
        if [(f["path"], f["qname"]) for f in ch.read(kmax)] == trace_read:
            ok.append(rel)
    return ok


def curve_agreement(mech, world, start, rels, budgets):
    """都复现了 trace 的 relation 之间，read(k) 在扫描预算上是否一致。"""
    if not rels:
        return False
    seqs = []
    for rel in rels:
        ch = M4FChain(mech, world, start, relation=rel)
        seqs.append({str(k): [(f["path"], f["qname"]) for f in ch.read(k)]
                     for k in budgets})
    for k in [str(k) for k in budgets]:
        if len({tuple(s[k]) for s in seqs}) > 1:
            return False
    return True


# ----------------------------------------------------------------- 归因（三臂）
def attribute_m4f(gold, abl, pool, budgets):
    """对消融产物的 B/S/A 三臂各做一遍 F0-F5；主口径为 B。

    F1 拆 F1a/F1b：
      F1a  gold 在池前 200 内，却被本实现的 by_file[:3] 排除
      F1b  gold 不在池前 200 内（P0 容量）
    F1a 再细分 f1a_reason：
      file_not_in_f10  该 gold 的文件根本没进 F=10
      cut_by_by_file_k 文件进了 F=10，但 in_file_rank > 3
    """
    mech = M.REGISTRY["M4F"]()
    rows, sb_rows = [], []
    for rec in abl["per_task"]:
        iid = rec["iid"]
        pairs = gold_pairs(gold[iid])
        if not pairs:
            continue
        gset = set(pairs)
        pool_rank = {(c["path"], c["qname"]): c["s0_rank"]
                     for c in pool[iid]["pool"]}
        w = world_for(iid)
        try:
            start = (w.function(*tuple(rec["plan_start"]))
                     if rec["plan_start"] else None)
            base = M4FChain(mech, w, start)
            allf_keys = {(f["path"], f["qname"]) for f in base.allf}
            C = base.keys(base.cands)
            f10 = set(base.files)
            seed_set = set(base.idx)
            reads = {"B": base.keys(base.read(mech.params["max_bodies"], op="body")),
                     "S": base.keys(base.read(mech.params["max_bodies"], op="sig")),
                     "A": set()}      # A = M4，不读源码

            for arm, mid in ARMS.items():
                pred = {(x[0], x[1]) for x in rec[arm]["pred"]}
                J = {(j["path"], j["qname"]): j
                     for j in (rec[arm]["judgments"] or [])}
                R = reads[arm]
                for (p, q) in pairs:
                    key = (p, q)
                    inf = w.function(p, q)
                    in_file = w.by_file(p)
                    n_in_file = len(in_file)
                    in_file_rank = next((i + 1 for i, f in enumerate(in_file)
                                         if f["qname"] == q), None)
                    j = J.get(key)
                    verdict = (j or {}).get("verdict")
                    ev = ((j or {}).get("evidence") or "").strip()
                    verb = None
                    if j and ev:
                        body = w.read_function(inf) if inf else ""
                        verb = bool(body) and norm(ev) in norm(body)
                    in_U, in_C, in_R, in_O = (key in allf_keys, key in C,
                                              key in R, key in pred)
                    judge_bad = ((verdict not in ("support", "counter"))
                                 or (not ev) or (verb is False))
                    in_pool = key in pool_rank

                    # 主口径：先判命中（F5），未命中的按 F0->F4 首次命中
                    if in_O:
                        cls = F5
                    elif not in_U:
                        cls = F0
                    elif not in_C:
                        cls = F1
                    elif not in_R:
                        cls = F2
                    elif judge_bad:
                        cls = F3
                    else:
                        cls = F4

                    # 协议 §2 字面序：F0->F5 首次命中（F5 在最后）
                    if not in_U:
                        lit = F0
                    elif not in_C:
                        lit = F1
                    elif not in_R:
                        lit = F2
                    elif judge_bad:
                        lit = F3
                    elif not in_O:
                        lit = F4
                    else:
                        lit = F5

                    sub = reason = None
                    if cls == F1:
                        sub = "F1a" if in_pool else "F1b"
                        if sub == "F1a":
                            reason = ("file_not_in_f10" if p not in f10
                                      else "cut_by_by_file_k")
                    rows.append({
                        "mech": "M4F", "arm": arm, "arm_mech": mid,
                        "iid": iid, "path": p, "qname": q,
                        "m": gold[iid]["m"], "m_bucket": m_bucket(gold[iid]["m"]),
                        "gold_class": cls, "gold_class_literal": lit,
                        "f1_subclass": sub, "f1a_reason": reason,
                        "pool_rank": pool_rank.get(key),
                        "in_pool_top200": in_pool,
                        "in_universe": in_U,
                        "in_seeds": key in seed_set, "in_candidate": in_C,
                        "in_read": in_R,
                        "judged": j is not None, "verdict": verdict,
                        "evidence_len": len(ev), "evidence_verbatim": verb,
                        "in_top10": in_O,
                        "file_in_f10": p in f10,
                        "in_file_rank": in_file_rank, "n_in_file": n_in_file,
                    })

            sb_rows.append(sb_one(iid, gset, base, mech, budgets, w))
        finally:
            w.close()
    return rows, {"sb": sb_rows}


def sb_one(iid, gset, base, mech, budgets, world):
    """一道题上的四类 SB 与 k 曲线（§3.2）。

    SB_read(k)  候选集固定；只读 k 个；输出 = 被读的 k 个里按现有排序取前 10。
    SB_F1       候选集放宽，其后步骤沿用机制（读取序仍为机制的）。
    SB_F2       读取序换 oracle，输出仍按机制排序取前 10。
    SB_F3       = SB_F2 + 被读到的 gold 必定产出正确判断。
    SB_F4       = SB_F3 + 被读到的 gold 必定进 top-10。
    """
    k_actual = mech.params["max_bodies"]
    out = {"iid": iid, "n_gold": len(gset), "k_actual": k_actual,
           "n_gold_in_candidates": len(gset & base.keys(base.cands)),
           "n_gold_in_read_actual": len(gset & base.keys(base.read(k_actual)))}

    def static_hits(k):
        return len(gset & base.keys(base.rank(base.read(k), budget=10)))

    out["static_read_curve"] = {str(k): static_hits(k) for k in budgets}
    out["static_at_k"] = static_hits(k_actual)

    f2, f3, f4 = {}, {}, {}
    for k in budgets:
        read = base.read(k, gold=gset)
        read_keys = base.keys(read)
        ranked = base.keys(base.rank(read, budget=10))
        f2[str(k)] = len(gset & read_keys & ranked)   # 输出仍受机制排序约束
        f3[str(k)] = len(gset & read_keys)            # 判断 oracle：判断对了即成功
        f4[str(k)] = len(gset & read_keys)            # 排序 oracle：被读到的必进前 10
    out["SB_F2_curve"], out["SB_F3_curve"], out["SB_F4_curve"] = f2, f3, f4

    f1 = {}
    for tag, kw in (("seeds_all", dict(seeds_all=True)),
                    ("universe", dict(universe=True))):
        big = M4FChain(mech, world, base.start, **kw)
        f1[tag] = {
            "at_k": len(gset & big.keys(big.rank(big.read(k_actual), budget=10))),
            "n_gold_in_candidates": len(gset & big.keys(big.cands)),
            "n_gold_in_read": len(gset & big.keys(big.read(k_actual))),
            "n_candidates": len(big.cands), "n_seeds": len(big.idx),
            "curve": {str(k): len(gset & big.keys(big.rank(big.read(k), budget=10)))
                      for k in budgets},
        }
    out["SB_F1"] = f1
    return out


# ----------------------------------------------------------------- 校验
def verify_chain(gold, abl, trace_path, mech, budgets):
    """M4F 候选链复算 vs trace-M4F，逐条比对。

    有效判据：种子序与 trace 的 signature_of 记录一致、读取集合与
    read_function 记录一致。这是**真正**能证明复算忠实的一条。
    """
    tr = {}
    with gzip.open(trace_path, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            tr.setdefault(d["iid"], []).append(d["records"])

    details = []
    for rec in abl["per_task"]:
        iid = rec["iid"]
        if not gold_pairs(gold[iid]):
            continue
        w = world_for(iid)
        try:
            start = (w.function(*tuple(rec["plan_start"]))
                     if rec["plan_start"] else None)
            base = M4FChain(mech, w, start)
            runs = tr.get(iid) or []
            sig = [(x["target"]["path"], x["target"]["qname"])
                   for x in runs[0] if x["op"] == "signature_of"]
            rf = [(x["target"]["path"], x["target"]["qname"])
                  for x in runs[0] if x["op"] == "read_function"]
            seed_keys = [(f["path"], f["qname"]) for p in base.files
                         for f in w.by_file(p)[:SEED_K]]
            read_keys = [(f["path"], f["qname"])
                         for f in base.read(mech.params["max_bodies"])]
            rels = infer_relations(mech, w, start, rf, mech.params["max_bodies"])
            details.append({
                "iid": iid, "n_trace_runs": len(runs),
                "seeds_match_trace_signature": seed_keys == sig,
                "read_match_trace": read_keys == rf,
                "relations_reproducing_trace": rels,
                "relation_unique": len(rels) == 1,
                "read_curve_agrees_across_relations": curve_agreement(
                    mech, w, start, rels, budgets),
                "n_seeds": len(seed_keys), "n_read": len(read_keys),
                "n_trace_sig": len(sig), "n_trace_rf": len(rf),
            })
        finally:
            w.close()

    n = len(details)
    res = {
        "check": "M4F 候选链复算 vs trace-M4F",
        "denominator": n,
        "seeds_match": sum(1 for d in details if d["seeds_match_trace_signature"]),
        "read_match": sum(1 for d in details if d["read_match_trace"]),
        "relation_ambiguous": sum(1 for d in details if not d["relation_unique"]),
        "k_curve_ambiguous": sum(1 for d in details
                                 if not d["read_curve_agrees_across_relations"]),
        "details": details,
    }
    res["pass"] = (n > 0 and res["seeds_match"] == n and res["read_match"] == n)
    return res


def verify_by_file_recompute(gold, abl, pool, mech):
    """pool_cache 能否复算 by_file()[:3]：**按文件**判定可校验性并报分母。

    pool_cache 只存前 200 个函数；world.by_file(path) 返回全仓。
    设某文件在池内 top-200 有 c 个函数：
      c >= 3  -> cache 版 [:3] 与真实版必然相同，计入可校验并校验
      c <  3  -> cache 不完整，跳过并计数（不是失败，是数据不可得）
    """
    files_total = files_verifiable = files_match = 0
    skipped, mismatches, per_task = [], [], []
    for rec in abl["per_task"]:
        iid = rec["iid"]
        w = world_for(iid)
        try:
            rank = {(c["path"], c["qname"]): c["s0_rank"]
                    for c in pool[iid]["pool"]}
            per_file_pool = Counter(p for (p, _) in rank)
            n_ok = n_ver = n_skip = 0
            for p in f10_files(w):
                real = [(f["path"], f["qname"]) for f in w.by_file(p)[:SEED_K]]
                c = per_file_pool.get(p, 0)
                files_total += 1
                if c < SEED_K:
                    n_skip += 1
                    skipped.append({"iid": iid, "path": p,
                                    "n_in_pool_top200": c,
                                    "n_real_functions": len(w.by_file(p)),
                                    "reason": "池内该文件不足 3 个函数，cache 不完整"})
                    continue
                files_verifiable += 1
                n_ver += 1
                cached = [(k["path"], k["qname"]) for k in
                          sorted([c2 for c2 in pool[iid]["pool"]
                                  if c2["path"] == p],
                                 key=lambda z: z["s0_rank"])][:SEED_K]
                if real == cached:
                    files_match += 1
                    n_ok += 1
                else:
                    mismatches.append({"iid": iid, "path": p,
                                       "real": real, "cached": cached})
            per_task.append({"iid": iid, "n_files": n_ver + n_skip,
                             "verifiable": n_ver, "match": n_ok, "skipped": n_skip})
        finally:
            w.close()

    return {
        "check": "pool_cache 复算 by_file()[:3]（按文件判定可校验性）",
        "files_total": files_total,
        "files_verifiable": files_verifiable,
        "files_match": files_match,
        "files_skipped": len(skipped),
        "denominator": files_verifiable,
        "skipped": skipped,
        "mismatches": mismatches,
        "per_task": per_task,
        "note": ("分母是**可校验的文件数**，不是题数，也不是全部文件数。"
                 "c < 3 的文件在结构上无法从 cache 复算，如实跳过并列出。"
                 "这条校验只用来标定「哪一层能从 pool_cache 复用」，"
                 "所有真正需要的 by_file 一律建真实 P1World。"),
        "pass": files_verifiable > 0 and files_match == files_verifiable,
    }


def verify_f10_crosscheck(gold, abl, pool, mech):
    """F=10 文件序能否从 pool_cache 复算（前 10 文件必在 top-200 内）。"""
    ok = 0
    n = 0
    bad = []
    for rec in abl["per_task"]:
        iid = rec["iid"]
        w = world_for(iid)
        try:
            real = f10_files(w)
            cache, seen = [], set()
            for c in pool[iid]["pool"]:
                if c["path"] not in seen:
                    seen.add(c["path"])
                    cache.append(c["path"])
                if len(cache) >= F_FILES:
                    break
            n += 1
            if real == cache:
                ok += 1
            else:
                bad.append({"iid": iid, "real": real, "cache": cache})
        finally:
            w.close()
    return {"check": "F=10 文件序可复用 pool_cache", "denominator": n,
            "match": ok, "mismatches": bad, "pass": ok == n and n > 0}


# ----------------------------------------------------------------- 汇总
def counts(rows, field="gold_class"):
    c = Counter(r[field] for r in rows)
    return {k: c.get(k, 0) for k in CLASSES}


def f1_split(rows):
    """F1 拆 F1a/F1b，F1a 再拆原因。只对 M4F 有意义（M0 无候选构造）。"""
    sub = Counter(r["f1_subclass"] for r in rows if r["gold_class"] == F1)
    reason = Counter(r["f1a_reason"] for r in rows
                     if r["gold_class"] == F1 and r["f1_subclass"] == "F1a")
    return {"F1a_pool_reachable_but_seed_cut": sub.get("F1a", 0),
            "F1b_out_of_pool": sub.get("F1b", 0),
            "F1a_reasons": {"file_not_in_f10": reason.get("file_not_in_f10", 0),
                            "cut_by_by_file_k": reason.get("cut_by_by_file_k", 0)}}


def stratified(rows, field="gold_class"):
    out = {}
    for bk in ("m=1", "m=2", "m>=3", "m=0(文件级)"):
        sub = [r for r in rows if r["m_bucket"] == bk]
        if sub:
            out[bk] = {"n_gold": len(sub), "classes": counts(sub, field)}
    return out


def saturate(sb_rows, key):
    ks = sorted({int(k) for r in sb_rows for k in r[key]})
    curve, best, best_k = {}, -1, None
    for k in ks:
        v = sum(r[key][str(k)] for r in sb_rows)
        curve[str(k)] = v
        if v > best:
            best, best_k = v, k
    return {"max": best, "k_needed_for_max": best_k, "curve": curve}


def sb_summary(sb_rows):
    if not sb_rows:
        return {}
    k_actual = sb_rows[0]["k_actual"]
    static_at_k = sum(r["static_at_k"] for r in sb_rows)
    at = lambda key: sum(r[key][str(k_actual)] for r in sb_rows)

    f1 = {}
    for tag in ("seeds_all", "universe"):
        sat = {"max": -1, "k_needed_for_max": None, "curve": {}}
        ks = sorted({int(k) for r in sb_rows for k in r["SB_F1"][tag]["curve"]})
        for k in ks:
            v = sum(r["SB_F1"][tag]["curve"][str(k)] for r in sb_rows)
            sat["curve"][str(k)] = v
            if v > sat["max"]:
                sat["max"], sat["k_needed_for_max"] = v, k
        f1[tag] = {
            "at_mechanism_k": sum(r["SB_F1"][tag]["at_k"] for r in sb_rows),
            "max": sat["max"], "k_needed_for_max": sat["k_needed_for_max"],
            "curve": sat["curve"],
            "n_gold_in_candidates_relaxed":
                sum(r["SB_F1"][tag]["n_gold_in_candidates"] for r in sb_rows),
            "mean_n_candidates": (sum(r["SB_F1"][tag]["n_candidates"] for r in sb_rows)
                                  / len(sb_rows)),
        }

    sb2, sb3, sb4 = (saturate(sb_rows, "SB_F2_curve"),
                     saturate(sb_rows, "SB_F3_curve"),
                     saturate(sb_rows, "SB_F4_curve"))
    v2, v3, v4 = at("SB_F2_curve"), at("SB_F3_curve"), at("SB_F4_curve")
    return {
        "n_task": len(sb_rows), "n_gold": sum(r["n_gold"] for r in sb_rows),
        "k_actual": k_actual,
        "static_at_k_actual": static_at_k,
        "n_gold_in_read_actual": sum(r["n_gold_in_read_actual"] for r in sb_rows),
        "SB_F1": f1,
        "SB_F2": {"at_mechanism_k": v2, **sb2},
        "SB_F3": {"at_mechanism_k": v3, **sb3},
        "SB_F4": {"at_mechanism_k": v4, **sb4},
        "diffs": {
            "SB_F2 - static": v2 - static_at_k,
            "SB_F2 - SB_F3": v2 - v3,
            "SB_F3 - SB_F4": v3 - v4,
            "SB_F2 - SB_F1[seeds_all]": v2 - f1["seeds_all"]["at_mechanism_k"],
            "SB_F2 - SB_F1[universe]": v2 - f1["universe"]["at_mechanism_k"],
        },
        "per_task": sb_rows,
    }


def legacy_v1_recap(gold, pool):
    """协议 §3 第一版口径的反例复算：把「oracle 优先读 gold」与「gold 因而进
    top-10」塌缩成一步后，读数恒等于「池内 gold 总数」，与 k 无关。"""
    in_pool = 0
    for iid in sorted(gold):
        pairs = gold_pairs(gold[iid])
        if not pairs:
            continue
        ranks = {(c["path"], c["qname"]) for c in pool[iid]["pool"]}
        in_pool += sum(1 for key in pairs if key in ranks)
    return {"constant_value": in_pool,
            "note": "k=10/20/50/100 下恒为此值 —— 第一版缺陷的复算证据，不用于任何结论"}


def seed_layer_300(gold, pool, mech):
    """300 题口径：by_file[:3] 这一层能容纳多少 gold（真实 P1World）。

    种子层是候选集的**上游**，execute 还会再截到 20 个，故它既不是候选集
    计数，也不是任何 SB 的上界。
    """
    rows = []
    todo = [iid for iid in sorted(gold) if gold_pairs(gold[iid])]
    for n, iid in enumerate(todo, 1):
        w = world_for(iid)
        try:
            files = f10_files(w)
            fset = set(files)
            seeds = {(f["path"], f["qname"]) for p in files
                     for f in w.by_file(p)[:SEED_K]}
            prank = {(c["path"], c["qname"]): c["s0_rank"]
                     for c in pool[iid]["pool"]}
            for (p, q) in gold_pairs(gold[iid]):
                rows.append({"iid": iid, "path": p, "qname": q,
                             "pool_rank": prank.get((p, q)),
                             "in_pool_top200": (p, q) in prank,
                             "in_f10_files": p in fset,
                             "in_seeds_by_file3": (p, q) in seeds})
        finally:
            w.close()
        if n % 50 == 0:
            print("    ... %d/%d" % (n, len(todo)), flush=True)
    return rows


# ----------------------------------------------------------------- 落盘
def write_artifacts(outdir, rows_m0, rows_m4f, summary, verification):
    with (outdir / "per_gold.jsonl").open("w", encoding="utf-8") as f:
        for r in rows_m0 + rows_m4f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "verification.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(rows_m0) + len(rows_m4f)


# ----------------------------------------------------------------- 主程序
def main():
    ap = argparse.ArgumentParser(
        description="零调用决策级归因：F0-F5（含 F1a/F1b 拆分）+ §3.2 同预算上界 SB")
    ap.add_argument("--outdir", default=None,
                    help="产物目录（默认 runs/early-probes/009-mechanism-library/<时间戳>-decision-attr）")
    ap.add_argument("--m0-run", default=None, help="M0 产物目录（默认最新 *-M0）")
    ap.add_argument("--m4f-abl", default=None,
                    help="M4F 消融 result.json（默认最新 *-M4F-ablation）")
    ap.add_argument("--m4f-real", default=None,
                    help="M4F 真实跑 result.json（默认最新 *-M4F-real）")
    ap.add_argument("--read-budgets", default=",".join(map(str, DEFAULT_READ_BUDGETS)),
                    help="SB 的读取预算扫描点，逗号分隔")
    ap.add_argument("--strict-chain", dest="strict_chain", action="store_true",
                    default=True, help="强制校验 M4F 候选链复算与 trace 逐条一致（默认开）")
    ap.add_argument("--no-strict-chain", dest="strict_chain", action="store_false",
                    help="跳过 trace 一致性校验（仅调试用，产物不得引用）")
    ap.add_argument("--seed-layer", dest="seed_layer", action="store_true", default=True,
                    help="计算 300 题口径的 by_file[:3] 种子层留存（约 15 分钟，默认开）")
    ap.add_argument("--no-seed-layer", dest="seed_layer", action="store_false",
                    help="跳过 300 题种子层")
    args = ap.parse_args()

    budgets = tuple(sorted({int(x) for x in args.read_budgets.split(",") if x.strip()}))
    outdir = Path(args.outdir) if args.outdir else (
        RUNS / (time.strftime("%Y%m%dT%H%M") + "-decision-attr"))
    outdir.mkdir(parents=True, exist_ok=True)

    m0_dir = Path(args.m0_run) if args.m0_run else latest("*-M0")
    abl_path = Path(args.m4f_abl) if args.m4f_abl else latest("*-M4F-ablation", "result.json")
    real_path = Path(args.m4f_real) if args.m4f_real else latest("*-M4F-real", "result.json")
    trace_path = real_path.parent / "trace-M4F.jsonl.gz"

    print("=" * 78)
    print("零调用决策级归因（F0-F5 + F1a/F1b + §3.2 SB）")
    print("=" * 78)
    print("gold 口径      %s（evaluate.load_gold，唯一读 gold 的模块）" % E.GOLD_KEY)
    print("M0 产物        %s" % m0_dir.name)
    print("M4F 消融       %s" % abl_path.parent.name)
    print("M4F 真实跑     %s" % real_path.parent.name)
    print("读取预算扫描   %s（M4F 实际 max_bodies=5）" % (budgets,))
    print("产物目录       %s" % outdir)

    gold = E.load_gold(P0.lite_ids())
    pool = load_pool_cache()
    n_gold_all = sum(len(gold_pairs(g)) for g in gold.values())
    n_func = sum(1 for g in gold.values() if g["function_level"])
    print("gold 题 %d（函数级 %d），gold 函数 %d\n" % (len(gold), n_func, n_gold_all))

    # ---------------- M0 ----------------
    rows_m0 = attribute_m0(gold, pool)
    s_m0 = counts(rows_m0)
    print("M0：%d 个 gold -> %s" % (len(rows_m0), s_m0))
    hits_total = 0
    with gzip.open(m0_dir / "per_task.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                hits_total += json.loads(line)["hits"]
    n_le10 = sum(1 for r in rows_m0
                 if r["pool_rank"] is not None and r["pool_rank"] <= 10)
    n_out = sum(1 for r in rows_m0 if r["pool_rank"] is None)

    # ---------------- M4F（三臂） ----------------
    abl = json.loads(abl_path.read_text(encoding="utf-8"))
    print("M4F：%d 题 x 3 臂，开始复算候选构造链（零模型调用）..." % abl["n"])
    t0 = time.time()
    rows_all, aux = attribute_m4f(gold, abl, pool, budgets)
    rows_m4f = [r for r in rows_all if r["arm"] == "B"]
    s_m4f = counts(rows_m4f)
    s_lit = counts(rows_m4f, "gold_class_literal")
    print("     B 臂 %d 个 gold -> %s   （%.0fs）"
          % (len(rows_m4f), s_m4f, time.time() - t0))
    print("     协议字面序（F5 最后）-> %s" % s_lit)
    print("     F1 拆分 -> %s" % f1_split(rows_m4f))
    for arm in ("S", "A"):
        rr = [r for r in rows_all if r["arm"] == arm]
        print("     %s 臂（%s）-> %s" % (arm, ARMS[arm], counts(rr)))

    abl_hits = sum(len(r["B"]["hits"]) for r in abl["per_task"])
    n_gold_m4f = sum(len(gold_pairs(gold[r["iid"]])) for r in abl["per_task"])

    # ---------------- 校验 ----------------
    checks, verification = [], {}
    mech = M.REGISTRY["M4F"]()
    if args.strict_chain:
        print("\n校验 1：M4F 候选链复算 vs trace-M4F ...")
        v = verify_chain(gold, abl, trace_path, mech, budgets)
        print("  分母 %d 题：种子序一致 %d，读取集合一致 %d"
              % (v["denominator"], v["seeds_match"], v["read_match"]))
        print("  relation 不唯一 %d，k 曲线有歧义 %d"
              % (v["relation_ambiguous"], v["k_curve_ambiguous"]))
        checks.append({"name": "M4F 候选链复算 == trace", "pass": v["pass"],
                       "got": "种子 %d/%d，读取 %d/%d"
                              % (v["seeds_match"], v["denominator"],
                                 v["read_match"], v["denominator"])})
        verification["chain_vs_trace"] = v
    else:
        verification["chain_vs_trace"] = {"skipped": True}

    print("\n校验 2：pool_cache 能否复算 by_file()[:3]（按文件判定）...")
    v = verify_by_file_recompute(gold, abl, pool, mech)
    print("  文件共 %d 个：可校验 %d（一致 %d），跳过 %d（池内该文件 <3 个）"
          % (v["files_total"], v["files_verifiable"], v["files_match"],
             v["files_skipped"]))
    checks.append({"name": "pool_cache 复算 by_file[:3]（可校验文件上）",
                   "pass": v["pass"],
                   "got": "%d/%d 一致，跳过 %d/%d"
                          % (v["files_match"], v["files_verifiable"],
                             v["files_skipped"], v["files_total"])})
    verification["by_file_recompute"] = v

    print("\n校验 3：F=10 文件序可复用 pool_cache ...")
    v = verify_f10_crosscheck(gold, abl, pool, mech)
    print("  一致 %d/%d" % (v["match"], v["denominator"]))
    checks.append({"name": "F=10 文件序可复用 pool_cache", "pass": v["pass"],
                   "got": "%d/%d" % (v["match"], v["denominator"])})
    verification["f10_crosscheck"] = v

    # 计数守恒（这些是**构造性质**的自检）
    checks += [
        {"name": "M0.F5 == sum(M0 per_task.hits)", "pass": s_m0[F5] == hits_total,
         "got": "%d vs %d" % (s_m0[F5], hits_total)},
        {"name": "M0.F0+F1+F5 == 372", "pass": sum(s_m0.values()) == n_gold_all,
         "got": "%d" % sum(s_m0.values())},
        {"name": "M0 无 F2/F3/F4（不读源码，定义性质）",
         "pass": s_m0[F2] + s_m0[F3] + s_m0[F4] == 0,
         "got": "%d" % (s_m0[F2] + s_m0[F3] + s_m0[F4])},
        {"name": "M0.F5 == #(池内名次<=10)", "pass": s_m0[F5] == n_le10,
         "got": "%d vs %d" % (s_m0[F5], n_le10)},
        {"name": "M0.F0 == #(池外/名次>200)", "pass": s_m0[F0] == n_out,
         "got": "%d vs %d" % (s_m0[F0], n_out)},
        {"name": "M4F(B).F5 == sum(B.hits)", "pass": s_m4f[F5] == abl_hits,
         "got": "%d vs %d" % (s_m4f[F5], abl_hits)},
        {"name": "M4F(B).F0+...+F5 == 该 12 题的 gold 数",
         "pass": sum(s_m4f.values()) == n_gold_m4f,
         "got": "%d vs %d" % (sum(s_m4f.values()), n_gold_m4f)},
    ]
    for arm in ("S", "A"):
        rr = [r for r in rows_all if r["arm"] == arm]
        arm_hits = sum(len(r[arm]["hits"]) for r in abl["per_task"])
        checks.append({"name": "M4F(%s).F0+...+F5 == %d" % (arm, n_gold_m4f),
                       "pass": sum(counts(rr).values()) == n_gold_m4f,
                       "got": "%d" % sum(counts(rr).values())})
        checks.append({"name": "M4F(%s).F5 == sum(%s.hits)" % (arm, arm),
                       "pass": counts(rr)[F5] == arm_hits,
                       "got": "%d vs %d" % (counts(rr)[F5], arm_hits)})

    failed = [c for c in checks if not c["pass"]]
    verification["checks"] = checks
    verification["failed"] = [c["name"] for c in failed]

    if failed:
        # **失败也落盘**：失败是证据，不留空目录
        summary = {
            "status": "failed",
            "failure_reason": failed,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "script": "scripts/2026-11-09-decision-attribution.py",
            "gold_key": E.GOLD_KEY,
            "M0": {"n_gold": len(rows_m0), "classes": s_m0},
            "M4F_B": {"n_gold": len(rows_m4f), "classes": s_m4f,
                      "f1_split": f1_split(rows_m4f)},
            "note": "硬性自检未通过，本文件中的数字不得引用为结论。",
        }
        n = write_artifacts(outdir, rows_m0, rows_all, summary, verification)
        print("\n" + "!" * 78)
        print("硬性自检未通过，拒绝输出结论。产物已落盘（供诊断）：")
        for c in failed:
            print("  FAIL  %s：%s" % (c["name"], c["got"]))
        print("  目录 %s（%d 行 per_gold.jsonl）" % (outdir, n))
        print("!" * 78)
        return 2

    # ---------------- 300 题口径的种子层 ----------------
    seed_rows, seed_stats = [], {}
    if args.seed_layer:
        print("\n300 题口径的种子层（by_file[:3]，真实 P1World，约 15 分钟）...")
        t0 = time.time()
        seed_rows = seed_layer_300(gold, pool, mech)
        n_seed = sum(1 for r in seed_rows if r["in_seeds_by_file3"])
        n_f10 = sum(1 for r in seed_rows if r["in_f10_files"])
        n_poolin = sum(1 for r in seed_rows if r["in_pool_top200"])
        cut = sum(1 for r in seed_rows
                  if r["in_pool_top200"] and not r["in_seeds_by_file3"])
        seed_stats = {"n_gold": len(seed_rows), "in_f10_files": n_f10,
                      "in_seeds_by_file3": n_seed,
                      "in_pool_top200": n_poolin,
                      "pool_reachable_but_seed_cut": cut,
                      "elapsed_s": round(time.time() - t0, 1)}
        print("  池内可达 gold %d/%d；其中被 by_file[:3] 排除 %d"
              % (n_poolin, len(seed_rows), cut))
        print("  实际进入种子层 %d/%d（%.0fs）"
              % (n_seed, len(seed_rows), time.time() - t0))
        (outdir / "seed_layer_300.json").write_text(
            json.dumps({"stats": seed_stats, "per_gold": seed_rows},
                       ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        print("\n跳过 300 题种子层（--no-seed-layer）")

    # ---------------- SB ----------------
    sb = sb_summary(aux["sb"])
    print("\n" + "=" * 78)
    print("§3.2 同预算上界 SB（**必须与「所需读取预算 k」一起读**）")
    print("=" * 78)
    print("题 %d，gold %d，机制读取预算 k=%d"
          % (sb["n_task"], sb["n_gold"], sb["k_actual"]))
    print("静态基线（机制自身读取序，同 k）  %d" % sb["static_at_k_actual"])
    print("实际被读到的 gold                %d" % sb["n_gold_in_read_actual"])
    for tag, label in (("seeds_all", "SB_F1 放开 by_file[:3]（仍限 F=10 文件）"),
                       ("universe", "SB_F1 候选集=全部可访问函数")):
        v = sb["SB_F1"][tag]
        print("%s  %d（k=%d，平均候选 %.0f）  最大 %d（k=%s）"
              % (label, v["at_mechanism_k"], sb["k_actual"],
                 v["mean_n_candidates"], v["max"], v["k_needed_for_max"]))
    for key, label in (("SB_F2", "SB_F2 读取 oracle               "),
                       ("SB_F3", "SB_F3 = SB_F2 + 判断正确        "),
                       ("SB_F4", "SB_F4 = SB_F3 + 排序到位        ")):
        v = sb[key]
        print("%s %d  最大 %d（k=%s）"
              % (label, v["at_mechanism_k"], v["max"], v["k_needed_for_max"]))
    print("\n两两之差（§3.1）：")
    for k, v in sb["diffs"].items():
        print("  %-32s %+d" % (k, v))
    print("\nk 曲线：")
    for tag in ("seeds_all", "universe"):
        print("  SB_F1[%s] %s" % (tag, sb["SB_F1"][tag]["curve"]))
    for key in ("SB_F2", "SB_F3", "SB_F4"):
        print("  %s %s" % (key, sb[key]["curve"]))

    leg = legacy_v1_recap(gold, pool)
    print("\n第一版口径负对照（§3.2 修订的必要性证据）：恒为 %d，与 k 无关"
          % leg["constant_value"])

    slots = 10
    ks = [int(k) for k in sb["SB_F2"]["curve"]]
    le = [k for k in ks if k <= slots]
    gt = [k for k in ks if k > slots]
    ok_identity = all(sb["SB_F2"]["curve"][str(k)] == sb["SB_F3"]["curve"][str(k)]
                      == sb["SB_F4"]["curve"][str(k)] for k in le)
    identity = {
        "output_slots": slots, "read_budget_actual": sb["k_actual"],
        "k_leq_slots": le, "k_gt_slots": gt,
        "verified_on_data": ok_identity,
        "explanation": (
            "SB_read(k) 的输出 = 被读的 k 个里按现有排序取前 10。当 k <= 10 时，"
            "排序后取前 10 就是**整个读取集合**，于是 SB_F2 = SB_F3 = SB_F4 = "
            "#(被读到的 gold)。这是 §3.2 设计的**构造恒等**，与数据无关。"
            "要分开三个决策点，必须让读取预算 k > 输出槽位数。"),
        "measured": {"SB_F2_curve": sb["SB_F2"]["curve"],
                     "SB_F3_curve": sb["SB_F3"]["curve"],
                     "SB_F4_curve": sb["SB_F4"]["curve"]},
    }
    print("\n构造恒等（k <= 10 时 SB_F2=SB_F3=SB_F4）：实测%s"
          % ("成立" if ok_identity else "不成立"))
    print("  k <= 10 区间 %s，k > 10 区间 %s" % (le, gt))

    # ---------------- 同 12 题 M0 vs M4F ----------------
    iids12 = {r["iid"] for r in abl["per_task"]}
    m0_12 = [r for r in rows_m0 if r["iid"] in iids12]
    s_m0_12 = counts(m0_12)
    print("\n" + "=" * 78)
    print("同 12 题上的 M0 vs M4F 对照（唯一可比的同题同 gold 口径）")
    print("=" * 78)
    print("%-5s %5s %s" % ("机制", "gold", " ".join("%4s" % c for c in CLASSES)))
    for tag, s, n in (("M0", s_m0_12, len(m0_12)), ("M4F", s_m4f, len(rows_m4f))):
        print("%-5s %5d %s" % (tag, n, " ".join("%4d" % s[c] for c in CLASSES)))

    print("\n按 m 分层（B 臂）：")
    for bk, v in stratified(rows_m4f).items():
        print("    %-12s gold %4d  %s" % (bk, v["n_gold"],
              " ".join("%s=%d" % (c, v["classes"][c]) for c in CLASSES)))
    print("按 m 分层（M0）：")
    for bk, v in stratified(rows_m0).items():
        print("    %-12s gold %4d  %s" % (bk, v["n_gold"],
              " ".join("%s=%d" % (c, v["classes"][c]) for c in CLASSES)))

    # ---------------- 落盘 ----------------
    summary = {
        "status": "ok",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "script": "scripts/2026-11-09-decision-attribution.py",
        "gold_key": E.GOLD_KEY,
        "zero_model_calls": True,
        "sources": {
            "gold": "experiments/009-mechanism-library/code/evaluate.py:load_gold",
            "pool_cache": str(POOL_CACHE.relative_to(ROOT)),
            "m0_run": str(m0_dir.relative_to(ROOT)),
            "m4f_ablation": str(abl_path.relative_to(ROOT)),
            "m4f_real": str(real_path.relative_to(ROOT)),
            "m4f_trace": str(trace_path.relative_to(ROOT)),
            "protocol": "docs/design/2026-11-09-决策级失败归因协议.md §2/§3.2/§4",
        },
        "n_gold_total": n_gold_all,
        "M0": {
            "n_gold": len(rows_m0), "classes": s_m0,
            "stratified": stratified(rows_m0),
            "pred_is_pool_top10": True,
            "note": ("M0 无读取/判断步骤，F2=F3=F4 恒为 0（定义性质，非测量）；"
                     "池内名次 11-200 的 131 个 gold 只能记 F1 —— M0 上 F1 与 F2 "
                     "不可区分，把这 131 读成「检查选择空间」是误读。"),
        },
        "M4F": {
            "n_gold": len(rows_m4f), "classes": s_m4f,
            "classes_literal_order": s_lit,
            "f1_split": f1_split(rows_m4f),
            "stratified": stratified(rows_m4f),
            "by_arm": {arm: counts([r for r in rows_all if r["arm"] == arm])
                       for arm in ARMS},
            "by_arm_f1_split": {arm: f1_split([r for r in rows_all
                                               if r["arm"] == arm])
                                for arm in ARMS},
            "note": ("先判 F5（命中）再按 F0->F4 首次命中归类；协议 §2 字面序会把"
                     "命中记成更早的类别，见 classes_literal_order。"
                     "F4/F5 用产物 pred（模型输出不可零调用复算）；"
                     "F0-F3 用复算的候选集/读取集，已与 trace 逐条对齐。"),
        },
        "M0_vs_M4F_same_12_tasks": {
            "M0": s_m0_12, "M4F_B": s_m4f,
            "note": ("M0 的 F0 是「池外 >200」，M4F 的 F0 是「全仓也不存在」。"
                     "两者不同源，协议 §2 明令不得相加或相比。"),
        },
        "seed_layer_300_tasks": (seed_stats or {"skipped": True}),
        "SB": sb,
        "SB_structural_identity": identity,
        "legacy_v1_negative_control": leg,
        "self_checks": checks,
        "protocol_issues": [
            {"where": "§2 归类优先序",
             "issue": ("字面序（F0->F5）会让已进 top-10 的 gold 被更早条件抓走，"
                       "使 F5 不等于命中数：M4F 上字面序 F5=%d，实际命中 %d。"
                       "本脚本改为先判 F5，两种口径都落盘，未改协议文件。"
                       % (s_lit[F5], abl_hits)),
             "action": "两种口径并列报告"},
            {"where": "§3.2 SB",
             "issue": ("SB_read(k) 输出 = 被读 k 个里排序取前 10，故 k <= 10 时"
                       "SB_F2 = SB_F3 = SB_F4 = #(被读到的 gold)，是构造恒等。"
                       "本题集机制 k=%d，三个决策点因此完全无法分开。"
                       "修订版修掉了「恒等于池内 gold 总数」那一层，但要分开"
                       "检查选择 / 证据产出 / 排序，必须让 k > 输出槽位数。"
                       % sb["k_actual"]),
             "action": "如实报告恒等，不编造差异"},
            {"where": "§2 F1 与 §1.1「决策空间」",
             "issue": ("M0 上「在宇宙内未进候选集」与「在候选集内未被选中」不可区分，"
                       "131 只能记 F1。§1.1 把它称作「决策空间」，与 §2 的 F1（容量/组织）"
                       "定义有张力。F1 内部还混了 F1a（本实现配置选择）与 F1b（容量）。"),
             "action": "记 F1 并拆 F1a/F1b；F1/F2 的分离只靠 M4F"},
        ],
        "verification": verification["checks"],
    }
    n = write_artifacts(outdir, rows_m0, rows_all, summary, verification)

    print("\n" + "=" * 78)
    print("硬性自检全部通过：")
    for c in checks:
        print("  PASS  %s  (%s)" % (c["name"], c["got"]))
    print("=" * 78)
    print("\n产物 %s" % outdir)
    print("  per_gold.jsonl      %d 行（M0 %d + M4F 三臂 %d）"
          % (n, len(rows_m0), len(rows_all)))
    print("  summary.json        计数 / F1a-F1b / 分层 / SB / 自检 / 协议异议")
    print("  verification.json   每项校验的分母、结论、不可校验清单")
    if seed_stats:
        print("  seed_layer_300.json 300 题口径的 by_file[:3] 种子层")
    return 0


if __name__ == "__main__":
    sys.exit(main())
