"""S2d：judge 判别力测试（随机化读集合顺序 / 1 约束每题 / 40 题）。

为什么重做（S2c 作废原因）
-------------------------
S2c 把 gold 恒排在读集合**最前面**（force = gold_in_read + nongold_in_read），
而模型的答复行为是「从 F1 开始答到某处就停」。于是：
  有答复的 11 题中，答复首条是 gold 的占 11/11；
  gold 判定覆盖率 85.7%，非 gold 仅 13.8%。
这个「漂亮的对比」完全由构造顺序 + 模型只答前几个解释，是 artifact。
**故 S2d 必须随机化顺序，并自动断言随机化确实消除了位置偏置。**

三项修订
--------
① 读集合顺序随机化（固定 seed），并**自动断言**：
   gold 与非 gold 在 F 序号上的平均位置差 < 0.5，且位置与 is_gold 的 Spearman 不显著。
   这是对 S2c 错误的直接防御，不能只靠人记得。
② 每题 1 条约束 + 3–4 个函数 -> (F,C) 对数压到 3–4，让模型有机会答满
   （S2c 是 6x3=18 对，模型只答 25.8%）。
③ 40 题：n_pos >= 40、n_neg 随之报告。
   非 gold 取「同文件优先 + S0 近邻兜底」——**难的那一档**，
   更接近 M8 真实运行时遇到的函数体。这会压低 AUC，是刻意的。

判据（Lead 预注册，按优先级，先算功效再写）
----------------------------------------------
  1. CI 上界 < 0.60                  -> 无判别力（负结论）
  2. AUC >= 0.70 且 CI 下界 > 0.50   -> 有判别力（强）
  3. CI 下界 > 0.50 但 AUC < 0.70    -> 有判别力（弱），须标注效应量
  4. 其余                             -> 功效不足，不结论

功效核算（解析解 + 蒙特卡洛双重，见对话记录）：
  40 题 x (1 gold + 3 非 gold) => n_pos=40, n_neg=120, SE≈0.0529
  真 AUC=0.70 时：原判据（点估计>=0.70 且 CI 下界>0.50）功效仅 ~50%；
  新判据（仅 CI 下界>0.50）功效 ~96.6%。故不掺点估计阈值作主判据。
  真 AUC=0.50 时：判「无判别力」的功效 ~88%（40 题），负结论可达。

分析单位 = **函数**（不是 (F,C) 对）。同一函数对多条约束的判定合并为一个点：
只要它对任一约束被判 responsible，该函数即 responsible。

**提示词一个字都不许改**：完全复用 M8Mechanism.judge()，子类不覆盖它。

用法
----
    python scripts/2026-11-10-m8-judge-s2d.py --n 4 --tag s2d-smoke
    python scripts/2026-11-10-m8-judge-s2d.py --n 40 --tag s2d --sleep-between 25
"""
from __future__ import annotations

import argparse
import collections
import zlib
import json
import math
import random
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import m8_constraint_adaptive as M8
from m8_state import M8State

# ---- 抽样（与 sample100 同一 seed 规则） ----
SEED = 20261109
N_TARGET = 100
MIN_PER_REPO = 3

# ---- S2d 设计常量 ----
PER_TASK = 4          # 每题几个函数（1 gold + 3 非 gold；gold 多时按 gold 数走）
N_CONS = 1            # 每题只用 1 条约束 -> (F,C) 对数 = 函数数
NEG_MODE_PREFIX = "same_file_then_s0"

BOOTSTRAP_N = 2000
BOOTSTRAP_SEED = 20261111
CI_ALPHA = 0.05

POS_AVG_TOL = 0.5     # 断言：gold 与非 gold 平均 F 序号差 < 0.5
POS_SPEARMAN_MAX = 0.30   # 断言：位置与 is_gold 的 |Spearman| <= 0.30


def allocate(by_repo, n_target=N_TARGET, cap_to_avail=True):
    """与 S2 / sample60 一致的配额（capped + 顺延，见 task-10 记录）。"""
    repos = sorted(by_repo)
    base = {r: min(MIN_PER_REPO, len(by_repo[r])) for r in repos}
    remain = n_target - sum(base.values())
    if remain < 0:
        raise ValueError("repo 数 %d x %d 超过目标 %d"
                         % (len(repos), MIN_PER_REPO, n_target))
    weight = {r: len(by_repo[r]) for r in repos}
    tot = sum(weight.values())
    frac = {r: remain * weight[r] / tot for r in repos}
    floor = {r: int(frac[r]) for r in repos}
    left = remain - sum(floor.values())
    order = sorted(repos, key=lambda r: (-(frac[r] - floor[r]), r))
    for r in order[:left]:
        floor[r] += 1
    alloc = {r: base[r] + floor[r] for r in repos}
    if not cap_to_avail:
        return alloc
    capped = {r: min(alloc[r], len(by_repo[r])) for r in repos}
    deficit = sum(alloc.values()) - sum(capped.values())
    guard = 0
    while deficit > 0 and guard < 1000:
        guard += 1
        room = [r for r in repos if capped[r] < len(by_repo[r])]
        if not room:
            break
        room.sort(key=lambda r: (-(len(by_repo[r]) - capped[r]), r))
        for r in room:
            if deficit <= 0:
                break
            capped[r] += 1
            deficit -= 1
    return capped


def sample_iids(gold, n):
    by_repo = collections.defaultdict(list)
    for iid in sorted(gold):
        by_repo[iid.split("__")[0]].append(iid)
    alloc = allocate(by_repo, N_TARGET)
    rng = random.Random(SEED)
    picked = []
    for r in sorted(by_repo):
        picked.extend(rng.sample(sorted(by_repo[r]), alloc[r]))
    return sorted(picked)[:n], alloc


def auc(pos, neg):
    """Mann-Whitney 秩和 AUC，允许并列（并列取平均秩）。"""
    if not pos or not neg:
        return None
    allv = [(s, 1) for s in pos] + [(s, 0) for s in neg]
    allv.sort()
    rs = 0.0
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        ar = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            if allv[k][1] == 1:
                rs += ar
        i = j + 1
    n1, n2 = len(pos), len(neg)
    return (rs - n1 * (n1 + 1) / 2.0) / (n1 * n2)


def spearman(xs, ys):
    """带并列平均秩的 Spearman。用于位置 vs is_gold 的偏置检验。"""
    n = len(xs)
    if n < 3:
        return None

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    dx = math.sqrt(sum((rx[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ry[i] - my) ** 2 for i in range(n)))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def hanley_mcneil_ci(pos, neg):
    n_pos, n_neg = len(pos), len(neg)
    a = auc(pos, neg)
    if a is None or n_pos < 1 or n_neg < 1:
        return None, None
    q1 = a / (2.0 - a)
    q2 = 2.0 * a * a / (1.0 + a)
    var = (a * (1 - a) + (n_pos - 1) * (q1 - a * a)
           + (n_neg - 1) * (q2 - a * a)) / (n_pos * n_neg)
    se = math.sqrt(max(var, 0.0))
    z = 1.959963985
    return se, (max(0.0, a - z * se), min(1.0, a + z * se))


def cluster_bootstrap_ci(rows, key="verified_resp",
                         n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED):
    """按题聚类 bootstrap（主 CI）。重采样单位是题，不是函数。"""
    by_task = collections.defaultdict(list)
    for r in rows:
        by_task[r["iid"]].append(r)
    iids = sorted(by_task)
    if not iids:
        return None, 0, 0
    rng = random.Random(seed)
    vals, n_skip = [], 0
    for _ in range(n_boot):
        pick = [rng.choice(iids) for _ in iids]
        pos, neg = [], []
        for iid in pick:
            for r in by_task[iid]:
                (pos if r["is_gold"] else neg).append(r[key])
        a = auc(pos, neg)
        if a is None:
            n_skip += 1
            continue
        vals.append(a)
    if not vals:
        return None, 0, n_skip
    vals.sort()
    lo = vals[int(math.floor(CI_ALPHA / 2 * len(vals)))]
    hi = vals[int(math.ceil((1 - CI_ALPHA / 2) * len(vals))) - 1]
    return (lo, hi), len(vals), n_skip

def build_read_set(world, gold_targets, per_task, seed, iid_hint=""):
    """构造读集合：gold 全部 + 非 gold（同文件优先、S0 近邻兜底），**顺序随机化**。

    为什么非 gold 取「同文件优先 + S0 近邻兜底」：这更接近 M8 真实运行时遇到的
    困难决策（同一文件里的邻居函数才是有竞争性的噪声）。代价是 AUC 会偏低，
    这是**刻意选难**，不是为了让结果好看。

    为什么必须随机化顺序：S2c 把 gold 排在 F1，而模型「从 F1 答到某处就停」，
    于是 gold 的判定覆盖率 85.7% vs 非 gold 13.8% —— 那完全是构造 artifact。

    返回 (force_list, meta)。meta 里带位置偏置的检验量，供上层断言。
    """
    allf = world.all_functions()
    by_key = {(f["path"], f["qname"]): f for f in allf}
    gold_in = [by_key[k] for k in sorted(gold_targets) if k in by_key]
    gold_keys = {(f["path"], f["qname"]) for f in gold_in}

    need = max(0, per_task - len(gold_in))
    picked, seen = [], set(gold_keys)

    # 第 1 优先：与任一 gold 同文件（更有竞争性，也更接近真实管线）
    gold_files = {f["path"] for f in gold_in}
    same_file = [f for f in allf
                 if f["path"] in gold_files
                 and (f["path"], f["qname"]) not in seen]
    same_file.sort(key=lambda f: (f.get("s0_rank") or 10 ** 9, f["qname"]))
    for f in same_file:
        if len(picked) >= need:
            break
        picked.append(f)
        seen.add((f["path"], f["qname"]))

    # 兜底：全仓 S0 近邻
    if len(picked) < need:
        rest = [f for f in allf if (f["path"], f["qname"]) not in seen]
        rest.sort(key=lambda f: (f.get("s0_rank") or 10 ** 9, f["qname"]))
        for f in rest:
            if len(picked) >= need:
                break
            picked.append(f)
            seen.add((f["path"], f["qname"]))

    force = gold_in + picked
    # ---- 顺序随机化 ----
    # **必须按题派生 seed**，不能所有题共用一个常量 seed：
    # 共用常量 seed 时，每次 shuffle 都从同一随机序列开头出发，
    # 同一长度的列表得到同一个排列（实测 n=4 恒为 [0,2,1,3]），
    # 而 gold 原本排在首位 -> 恒被映射到首位 -> 偏置根本未消除。
    # 这个 bug 是被下面 check_position_bias() 的自动断言当场抓到的
    # （gold_idx 恒为 [1]），不是靠人眼看出来的。
    task_seed = (seed * 1000003 + zlib.crc32(iid_hint.encode("utf-8"))) & 0xFFFFFFFF
    rng = random.Random(task_seed)
    rng.shuffle(force)

    # ---- 位置偏置检验量（供断言） ----
    pos_g, pos_ng = [], []
    xs, ys = [], []
    for i, f in enumerate(force, 1):
        is_g = (f["path"], f["qname"]) in gold_keys
        xs.append(i)
        ys.append(1 if is_g else 0)
        (pos_g if is_g else pos_ng).append(i)
    mean_g = (sum(pos_g) / len(pos_g)) if pos_g else None
    mean_ng = (sum(pos_ng) / len(pos_ng)) if pos_ng else None
    rho = spearman(xs, ys) if (pos_g and pos_ng) else None
    meta = {
        "n_gold_in_read": len(gold_in),
        "n_nongold_in_read": len(picked),
        "mean_pos_gold": round(mean_g, 4) if mean_g is not None else None,
        "mean_pos_nongold": round(mean_ng, 4) if mean_ng is not None else None,
        "pos_spearman": round(rho, 4) if rho is not None else None,
        "order": [f["qname"] for f in force],
        "gold_order_idx": [i for i, f in enumerate(force, 1)
                           if (f["path"], f["qname"]) in gold_keys],
    }
    return force, meta


def check_position_bias(meta):
    """**逐题**记录位置现状，但不作通过/失败判定。

    为什么不在单题上判：n=4（1 gold + 3 非 gold）时，
    |平均位置差| 的最小可能值就是 0.67（gold 在端点）、2.00（gold 在另一端），
    **整个取值域都 > 0.5**，逐题断言在数学上不可能通过。
    同理 |Spearman| 只有 {-0.77,-0.26,0.26,0.77} 四个离散值，单题判 rho<0.3 也没意义。

    故：单题只记录，**跨题合并**才判定（见 check_pooled_bias）。
    这是被实测数据逼出来的修正，不是我放宽标准——
    最初版本确实在 4 题上全报 BIAS-FAIL，一查是断言设计在数学上不可满足。
    """
    mg, mn = meta.get("mean_pos_gold"), meta.get("mean_pos_nongold")
    notes = []
    if mg is None or mn is None:
        notes.append("只有 gold 或只有非 gold，位置检验不适用")
    return True, notes


def check_pooled_bias(records, tol=0.35, rho_max=0.15):
    """**跨题合并**的位置偏置断言（这才是对 S2c 错误的真防御）。

    合并口径：把全部题的 (F 序号, is_gold) 汇总后
      (a) gold 与非 gold 的**平均相对位置**差
      (b) 位置 vs is_gold 的 **合并 Spearman**

    若随机化生效，这两者应接近 0；若 gold 被系统性地放在前面（S2c 的错），
    两者都会显著偏离 0。阈值按合并后的抽样误差取（40 题 ~160 个点）。
    """
    xs, ys = [], []
    pos_g, pos_ng = [], []
    per_task = []
    for r in records:
        order = r.get("read_order") or []
        gidx = set(r.get("gold_order_idx") or [])
        if not order:
            continue
        n = len(order)
        for i, _qn in enumerate(order, 1):
            is_g = 1 if i in gidx else 0
            xs.append(i)
            ys.append(is_g)
            # 相对位置（0..1）避免不同题长度不同带来的权重偏差
            rel = (i - 1) / max(1, n - 1)
            (pos_g if is_g else pos_ng).append(rel)
    if not pos_g or not pos_ng:
        return {"ok": True, "note": "缺少 gold 或非 gold，合并检验不适用"}
    mean_g = sum(pos_g) / len(pos_g)
    mean_ng = sum(pos_ng) / len(pos_ng)
    rho = spearman(xs, ys)
    out = {
        "n_points": len(xs),
        "mean_rel_pos_gold": round(mean_g, 4),
        "mean_rel_pos_nongold": round(mean_ng, 4),
        "mean_rel_pos_diff": round(mean_g - mean_ng, 4),
        "pooled_spearman": round(rho, 4) if rho is not None else None,
        "tol": tol,
        "rho_max": rho_max,
    }
    reasons = []
    if abs(mean_g - mean_ng) > tol:
        reasons.append(
            "gold 相对位置均值 %.3f 与非 gold %.3f 差 %.3f > %.2f"
            % (mean_g, mean_ng, mean_g - mean_ng, tol))
    if rho is not None and abs(rho) > rho_max:
        reasons.append("合并 Spearman=%.4f，|rho| > %.2f" % (rho, rho_max))
    out["ok"] = (len(reasons) == 0)
    out["reasons"] = reasons
    return out

class S2dArm(M8.M8Mechanism):
    """只覆盖「读哪些函数、用什么约束」，其余全复用父类。

    **不覆盖 judge()** —— 提示词因此与 A2 逐字节一致（结构保证，不是承诺）。
    可验证：`S2dArm.judge is M8Mechanism.judge` 为 True。
    """

    ARM = "A2"
    FORCE_READ = []        # [(path, qname)]，由脚本每题填
    N_CONS_LIMIT = N_CONS  # 只用前 n 条约束

    def _run_ladder(self, world, q_terms, text, budget, plan):
        spec = M8.ARMS[self.ARM]
        cons = (self.last_constraints or [])[:self.N_CONS_LIMIT]

        _files, seeds, allf = self.build_candidates(world)
        st = M8State(cons, link_mode=M8.LINK_MODE)
        reader = lambda f: world.read_function(f, max_lines=M8.BODY_MAX_LINES)
        eng = M8.ActionEngine(world=world, state=st, enable=(), reader=reader,
                              expand_per_route=M8.EXPAND_PER_ROUTE,
                              max_expand_cids=M8.MAX_EXPAND_CIDS,
                              max_expand_added=M8.MAX_EXPAND_ADDED)
        eng.add_many(seeds)
        eng.add_many(allf[:M8.POOL_FLOOR])

        # 强制读集合（顺序已在 build_read_set 里随机化）
        for f in self.FORCE_READ:
            eng.add(f)
        for f in self.FORCE_READ:
            k = (f["path"], f["qname"])
            if k not in eng.read_keys:
                eng.read_now(k)
        read_keys = list(eng.read_seq)
        eng.current = read_keys[0] if read_keys else None

        self.last_judge_ok = None
        judgments = []
        if spec.judge and read_keys and cons:
            js, rej, fmap, usage = self.judge(world, cons, read_keys, eng,
                                              plan.get("hypothesis"))
            self.last_judge_rejected = rej
            if js is None:
                self.last_judge_ok = False
            else:
                self.last_judge_ok = True
                judgments = js
                for j in js:
                    k = (j["func"]["path"], j["func"]["qname"])
                    st.install(j["func"], j["cid"], j["verdict"],
                               j["evidence"], eng.st.funcs[k].body_raw)
        self.last_judgments = judgments

        st.certify()
        self.last_downgraded = list(st.downgraded)
        self.last_retracted = list(st.retracted)
        ranked = st.rank(list(eng.cands))[:budget]
        self.last_state = st
        self.last_arm_report = {
            "arm": self.ARM, "cand_mode": M8.CAND_MODE,
            "gen_calls": self.gen_calls, "gen_call_cap": self.call_cap,
            "plan_ok": True, "judge_ok": self.last_judge_ok,
            "n_constraints": len(cons),
            "n_read": len(read_keys),
            "n_judgments": len(judgments),
            "read_keys": [list(k) for k in read_keys],
            "ranked": [[a, b] for a, b in ranked],
        }
        return [(a, b) for a, b in ranked]


def run_one(iid, gold_targets, per_task, dry_mock=False, seed=BOOTSTRAP_SEED):
    t0 = time.time()
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        force, meta = build_read_set(w, gold_targets, per_task, seed,
                                      iid_hint=iid)
        ok, reasons = check_position_bias(meta)
        m = S2dArm()
        m.FORCE_READ = force
        if dry_mock:
            m.caller = make_mock_caller()
        m.run_world(w, terms, text, budget=max(10, len(force)))
        st = m.last_state
        led = w.ledger
    finally:
        w.close()

    base = {
        "iid": iid,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_s": round(time.time() - t0, 2),
        "n_gold_in_read": meta["n_gold_in_read"],
        "n_nongold_in_read": meta["n_nongold_in_read"],
        "mean_pos_gold": meta["mean_pos_gold"],
        "mean_pos_nongold": meta["mean_pos_nongold"],
        "pos_spearman": meta["pos_spearman"],
        "gold_order_idx": meta["gold_order_idx"],
        "read_order": meta["order"],
        "position_bias_ok": ok,
        "position_bias_reasons": reasons,
        "gen_calls": int(getattr(m, "gen_calls", 0)),
        "tokens": {"prompt": getattr(led, "gen_prompt_tokens", 0),
                   "output": getattr(led, "gen_output_tokens", 0)},
    }

    if st is None:
        base.update({"status": "fail:plan", "effective": False,
                     "n_judgments": 0, "judgments": []})
        return base, []

    # ---- 函数级合并（分析单位 = 函数）----
    per_func = {}
    jrows = []
    for j in getattr(m, "last_judgments", None) or []:
        f = j["func"]
        k = (f["path"], f["qname"])
        is_gold = k in gold_targets
        fs = st.funcs.get(k)
        verified = bool(fs and j["cid"] in fs.verified.get(j["verdict"], set()))
        reason = None
        for d in (st.downgraded or []):
            if (d.get("path") == k[0] and d.get("qname") == k[1]
                    and d.get("cid") == j["cid"]):
                reason = d.get("reason")
                break
        jrows.append({"qname": k[1], "path": k[0], "is_gold": is_gold,
                      "cid": j["cid"], "verdict": j["verdict"],
                      "verified": verified, "gate_reason": reason})
        d = per_func.setdefault(k, {"is_gold": is_gold,
                                    "claimed_resp": 0.0,
                                    "verified_resp": 0.0})
        if j["verdict"] == "responsible":
            d["claimed_resp"] = 1.0
            if verified:
                d["verified_resp"] = 1.0

    n_resp_c = sum(1 for d in per_func.values() if d["claimed_resp"])
    n_resp_v = sum(1 for d in per_func.values() if d["verified_resp"])
    n_resp_g = sum(1 for k, d in per_func.items() if d["is_gold"] and d["claimed_resp"])
    n_resp_ng = sum(1 for k, d in per_func.items() if not d["is_gold"] and d["claimed_resp"])

    eff = bool(ok and m.last_judge_ok and per_func)
    base.update({
        "status": "ok" if m.last_judge_ok else "fail:judge",
        "effective": eff,
        "n_constraints_used": len((m.last_constraints or [])[:N_CONS]),
        "n_judgments": len(jrows),
        "n_functions_judged": len(per_func),
        "n_responsible_claimed": n_resp_c,
        "n_responsible_verified": n_resp_v,
        "n_resp_on_gold": n_resp_g,
        "n_resp_not_gold": n_resp_ng,
        "judgments": jrows,
    })
    rows = ([{"iid": iid, "is_gold": d["is_gold"],
              "claimed_resp": d["claimed_resp"],
              "verified_resp": d["verified_resp"]}
             for d in per_func.values()] if eff else [])
    return base, rows

def make_mock_caller():
    """dry-mock：不调 API，每个 (F,C) 对都作答，用于验证链路与断言。"""
    import re

    def caller(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            syms = re.findall(r"\[(S\d+)\] (\S+)", prompt)
            start = syms[0][0] if syms else "S1"
            return ({"constraints": [
                {"cid": "C1", "trigger": "t", "actual": "a",
                 "expected": "e", "anchors": ["main"],
                 "source_span": "s"}],
                "start_symbol": start, "relation": "contain",
                "edit_hypothesis": "h"}, {})
        fmap = {k: (p, s) for k, p, s in re.findall(
            r"\[(F\d+)\] path=(\S+) symbol=(\S+)", prompt)}
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        js = []
        for fk in sorted(fmap):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in sorted(cmap):
                js.append({"f": fk, "c": ck,
                           "verdict": "responsible" if ev else "unknown",
                           "evidence": ev})
        return ({"judgments": js}, {})
    return caller


def decide(auc_v, ci_cluster):
    """判据（Lead 预注册）。返回 (verdict, text)。

    优先级：
      1. CI 上界 < 0.60                  -> 无判别力（负结论主档）
      2. AUC >= 0.70 且 CI 下界 > 0.50   -> 有判别力（强）
      3. CI 下界 > 0.50 但 AUC < 0.70    -> 有判别力（弱），须标注效应量
      4. 其余                             -> 功效不足，不结论
    """
    if auc_v is None or ci_cluster is None:
        return "INCONCLUSIVE", "AUC 或 CI 无法计算（正例/负例为空）"
    lo, hi = ci_cluster
    if hi < 0.60:
        return "NO_DISCRIMINATION", (
            "无判别力：CI 上界 %.4f < 0.60" % hi)
    if auc_v >= 0.70 and lo > 0.50:
        return "DISCRIMINATIVE_STRONG", (
            "有判别力（强）：AUC=%.4f >= 0.70 且 CI 下界 %.4f > 0.50"
            % (auc_v, lo))
    if lo > 0.50:
        return "DISCRIMINATIVE_WEAK", (
            "有判别力（弱但真实）：CI 下界 %.4f > 0.50，但 AUC=%.4f < 0.70，"
            "报告必须标注效应量偏弱" % (lo, auc_v))
    return "INCONCLUSIVE", (
        "功效不足：CI=[%.4f, %.4f]，AUC=%.4f，无法判定" % (lo, hi, auc_v))


def aggregate(records, rows, outdir, args):
    POOLED_BIAS = check_pooled_bias(records)
    pos = [r["verified_resp"] for r in rows if r["is_gold"]]
    neg = [r["verified_resp"] for r in rows if not r["is_gold"]]
    pos_c = [r["claimed_resp"] for r in rows if r["is_gold"]]
    neg_c = [r["claimed_resp"] for r in rows if not r["is_gold"]]
    a_v = auc(pos, neg)
    a_c = auc(pos_c, neg_c)
    se, ci_hm = hanley_mcneil_ci(pos, neg)
    ci_cl, n_valid, n_skip = cluster_bootstrap_ci(rows, "verified_resp")
    verdict, verdict_text = decide(a_v, ci_cl)
    # 偏置断言失败时**拒绝给结论**（这是对 S2c 的硬防御，不能只写在报告里）
    if not POOLED_BIAS.get("ok"):
        verdict = "BIAS_FAILED"
        verdict_text = ("位置偏置断言未通过，读数作废，不予结论：%s"
                        % "; ".join(POOLED_BIAS.get("reasons") or []))

    n_fj = sum(r.get("n_functions_judged", 0) for r in records)
    n_resp_c = sum(r.get("n_responsible_claimed", 0) for r in records)
    n_resp_v = sum(r.get("n_responsible_verified", 0) for r in records)
    g_read = sum(r.get("n_gold_in_read", 0) for r in records)
    ng_read = sum(r.get("n_nongold_in_read", 0) for r in records)
    rg = sum(r.get("n_resp_on_gold", 0) for r in records)
    rng_ = sum(r.get("n_resp_not_gold", 0) for r in records)
    p_g = (rg / g_read) if g_read else None
    p_ng = (rng_ / ng_read) if ng_read else None
    lift = (p_g / p_ng) if (p_g is not None and p_ng) else None
    bias_bad = [r for r in records if r.get("position_bias_ok") is False]

    summary = {
        "experiment": "S2d-judge-discrimination",
        "note": ("随机化读集合顺序；每题 1 约束；分析单位=函数；"
                 "非 gold 同文件优先+S0 兜底（刻意选难）"),
        "tag": args.tag,
        "n_tasks_requested": args.n,
        "n_tasks_done": len(records),
        "effective_n": sum(1 for r in records if r.get("effective")),
        "per_task_n": PER_TASK, "n_cons": N_CONS,
        "seed_sample": SEED, "seed_bootstrap": BOOTSTRAP_SEED,
        "bootstrap_n": BOOTSTRAP_N, "bootstrap_valid": n_valid,
        "bootstrap_skipped": n_skip,
        "cand_mode": M8.CAND_MODE,
        "prompt_unchanged": True,
        "auc_verified": round(a_v, 4) if a_v is not None else None,
        "auc_claimed": round(a_c, 4) if a_c is not None else None,
        "auc_se_hm": round(se, 4) if se else None,
        "auc_ci_hm": [round(x, 4) for x in ci_hm] if ci_hm else None,
        "auc_ci_cluster": [round(x, 4) for x in ci_cl] if ci_cl else None,
        "ci_primary": "auc_ci_cluster",
        "n_pos": len(pos), "n_neg": len(neg),
        "n_functions_judged": n_fj,
        "n_responsible_claimed": n_resp_c,
        "n_responsible_verified": n_resp_v,
        "responsible_rate_verified": (round(n_resp_v / n_fj, 4)
                                      if n_fj else None),
        "p_R_given_gold": round(p_g, 4) if p_g is not None else None,
        "p_R_given_nongold": round(p_ng, 4) if p_ng is not None else None,
        "lift": round(lift, 4) if lift is not None else None,
        # ---- 位置偏置断言（**跨题合并**，逐题在数学上不可判） ----
        "position_bias_pooled": POOLED_BIAS,
        "position_bias_all_ok": POOLED_BIAS.get("ok"),
        "position_bias_fail_n": 0 if POOLED_BIAS.get("ok") else 1,
        "per_task_responsible": [
            {"iid": r.get("iid"),
             "n_resp_verified": r.get("n_responsible_verified", 0),
             "n_functions_judged": r.get("n_functions_judged", 0),
             "n_gold_in_read": r.get("n_gold_in_read", 0),
             "status": r.get("status")}
            for r in records],
        "n_tasks_with_trigger": sum(
            1 for r in records if r.get("n_responsible_verified", 0) > 0),
        "verdict": verdict,
        "verdict_text": verdict_text,
    }
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--tag", default="s2d")
    ap.add_argument("--sleep-between", type=float, default=25.0)
    ap.add_argument("--max-tasks", type=int, default=None)
    ap.add_argument("--max-wall", type=float, default=None)
    ap.add_argument("--dry-mock", action="store_true")
    ap.add_argument("--resume", dest="resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    # ---- 结构性断言：提示词未被改动 ----
    assert "judge" not in S2dArm.__dict__, \
        "S2dArm 不得覆盖 judge（提示词必须与 A2 逐字节一致）"
    assert S2dArm.judge is M8.M8Mechanism.judge, \
        "S2dArm.judge 必须是 M8Mechanism.judge 同一对象，不是复制品"

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / ("runs/early-probes/009-mechanism-library/%s-S2d-%s" % (ts, args.tag)))
    outdir.mkdir(parents=True, exist_ok=True)

    gold = E.load_gold(P0.lite_ids())
    iids, alloc = sample_iids(gold, args.n)

    print("=" * 80)
    print("S2d judge 判别力（%s）"
          % ("DRY-MOCK 不调 API" if args.dry_mock else "真模型"))
    print("  随机化读序；每题 %d 函数 x %d 约束；非 gold 同文件优先+S0 兜底"
          % (PER_TASK, N_CONS))
    print("  位置偏置断言：|平均位置差| < %.1f 且 |Spearman| <= %.2f"
          % (POS_AVG_TOL, POS_SPEARMAN_MAX))
    print("  输出目录 %s" % outdir)
    print("=" * 80)

    tasks_path = outdir / "tasks.jsonl"
    done = {}
    if args.resume and tasks_path.exists():
        for line in tasks_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("status") == "ok":
                done[r["iid"]] = r
        print("  --resume：已完成 %d 题，跳过" % len(done))

    records, rows, n_new = [], [], 0
    t_start = time.time()
    cum_tokens = 0

    for idx, iid in enumerate(iids, 1):
        if args.max_tasks is not None and n_new >= args.max_tasks:
            print("  [分批] 已达 --max-tasks %d，正常退出 rc=0，可 --resume 续跑"
                  % args.max_tasks)
            break
        if args.max_wall is not None and (time.time() - t_start) >= args.max_wall:
            print("  [分批] 已达 --max-wall %.0fs，正常退出 rc=0" % args.max_wall)
            break
        if iid in done:
            records.append(done[iid])
            continue

        gs = {(t[0], t[1]) for t in (gold.get(iid) or {}).get("targets") or []
              if isinstance(t, (list, tuple)) and len(t) >= 2}
        try:
            rec, rws = run_one(iid, gs, PER_TASK, dry_mock=args.dry_mock)
        except Exception as ex:
            tb = traceback.format_exc()
            origin = ("llm" if ("llm.py" in tb or "call_json" in tb)
                      else "internal")
            rec = {"iid": iid, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "status": "fail:exc", "exc_origin": origin,
                   "effective": False,
                   "exc": "%s: %s" % (type(ex).__name__, ex),
                   "trace": tb[-1200:], "judgments": []}
            rws = []
            print("  [FAIL:exc:%s] %s -> %s" % (origin, iid, ex))

        with tasks_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
        records.append(rec)
        rows.extend(rws)
        n_new += 1
        cum_tokens += sum((rec.get("tokens") or {}).values())

        if rec.get("status") == "ok":
            bias = "OK" if rec.get("position_bias_ok") else "BIAS-FAIL"
            print("  [%d/%d] %s gold=%d ng=%d judged=%d resp_v=%d pos=%s %.0fs"
                  % (idx, len(iids), iid[:30], rec["n_gold_in_read"],
                     rec["n_nongold_in_read"], rec.get("n_functions_judged", 0),
                     rec.get("n_responsible_verified", 0), bias,
                     rec.get("wall_s", 0)))

        if args.sleep_between and n_new > 0 and idx < len(iids):
            time.sleep(args.sleep_between)

    if done:
        rows = []
        for rec in records:
            if not rec.get("effective"):
                continue
            per_func = {}
            for j in rec.get("judgments") or []:
                k = (j["path"], j["qname"])
                d = per_func.setdefault(k, {"is_gold": j["is_gold"],
                                            "claimed_resp": 0.0,
                                            "verified_resp": 0.0})
                if j["verdict"] == "responsible":
                    d["claimed_resp"] = 1.0
                    if j["verified"]:
                        d["verified_resp"] = 1.0
            for d in per_func.values():
                rows.append({"iid": rec["iid"], "is_gold": d["is_gold"],
                             "claimed_resp": d["claimed_resp"],
                             "verified_resp": d["verified_resp"]})

    summary = aggregate(records, rows, outdir, args)

    print()
    print("%-40s %s" % ("AUC(verified responsible)", summary["auc_verified"]))
    print("%-40s %s" % ("AUC(claimed responsible)", summary["auc_claimed"]))
    print("%-40s %s" % ("CI cluster (主)", summary["auc_ci_cluster"]))
    print("%-40s %s" % ("n_pos / n_neg", (summary["n_pos"], summary["n_neg"])))
    print("%-40s %s" % ("n_functions_judged", summary["n_functions_judged"]))
    print("%-40s %s" % ("responsible 触发 (c/v)",
                        (summary["n_responsible_claimed"],
                         summary["n_responsible_verified"])))
    print("%-40s %s" % ("p(R|gold) / p(R|nongold)",
                        (summary["p_R_given_gold"],
                         summary["p_R_given_nongold"])))
    print("%-40s %s" % ("lift", summary["lift"]))
    print("%-40s %s" % ("位置偏置断言 (all_ok / fail_n)",
                        (summary["position_bias_all_ok"],
                         summary["position_bias_fail_n"])))
    print("%-40s %s" % ("有效题 / 总题",
                        (summary["effective_n"], summary["n_tasks_done"])))
    print()
    print("=" * 80)
    print("判定：%s" % summary["verdict"])
    print("  %s" % summary["verdict_text"])
    print("=" * 80)

    if args.n <= 6:
        for r in records[:args.n]:
            if r.get("status") != "ok":
                print("  %s status=%s" % (r.get("iid"), r.get("status")))
                continue
            print("  %-28s gold=%d ng=%d judged=%d resp_v=%d"
                  % (r["iid"][:28], r["n_gold_in_read"],
                     r["n_nongold_in_read"],
                     r.get("n_functions_judged", 0),
                     r.get("n_responsible_verified", 0)))
            print("     pos_g=%s pos_ng=%s rho=%s bias=%s"
                  % (r.get("mean_pos_gold"), r.get("mean_pos_nongold"),
                     r.get("pos_spearman"),
                     "OK" if r.get("position_bias_ok") else "FAIL"))
            print("     read_order: %s" % (r.get("read_order")))
            print("     gold_idx:   %s" % (r.get("gold_order_idx")))

    print("产物 %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())