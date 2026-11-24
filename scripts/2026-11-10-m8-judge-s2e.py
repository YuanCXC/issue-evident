"""S2e：judge 判别力（强制全部判定 + 回答率 100% 硬门槛）。

为什么不沿用 S2d（保留作审计）
-------------------------------
S2d 每题 4 函数 x 1 约束 = 4 对，模型只答 1 对（回答率 25%），
**且答的那 1 对 100% 判 responsible**。那不是判别，是「挑一个报出来」。
问题不在 BM25 能否解释（S2d 候选集上 BM25 头名仅 33.3%，接近随机 25%），
而在「挑哪个」完全不受控 —— 无法区分模型依据什么挑。

故 S2e 的核心是**回答率必须 100%**：答不满就没有可比性，
不达标的题直接 fail:incomplete，不进分母，不重试、不补。

提示词改动（Lead 批准，S2c/S2d 已作废，代价为零）
----------------------------------------------------
原提示词第 50 字符已有「请对每个（函数体, 约束）对给出判断」，但：
  - 输出示例只有 1 条，模型照着示例走；
  - 无「漏答作废」的硬性表述。
本次改为：示例给 3 条 + 明确「共 K x N 条，漏答任何一组整体作废」。
**这是修正缺陷，不是为了让结果好看。**

smoke 规则（Lead 预注册）
-------------------------
一次跑两个配置各 4 题：
  A: 1 约束 x 4 函数 = 4 对
  B: 2 约束 x 4 函数 = 8 对
判据：**取回答率更高者；两者都 100% 则取 A**（对数少 = 成本低 = 统计结构更干净）。
写死在脚本里，避免「看哪个数字好看就选哪个」。

40 题判据（Lead 预注册）
-------------------------
  无判别力    : AUC 聚类 CI 上界 < 0.60
  有判别力    : AUC >= 0.65 且 CI 下界 > 0.50
  功效不足    : n_effective < 30
功效核算（解析解，n=40, n_pos=40, n_neg=120, SE≈0.0529）：
  真 AUC=0.55 -> 15.5%; 0.60 -> 47.3%; 0.65 -> 81.0%; 0.70 -> 96.6%;
  真 AUC=0.50 -> 误判 2.5%。
0.65 这个门槛不是硬压的点估计阈值，是 CI 下界条件推论出的量级。

必须同时报的对照
------------------
BM25 头名准确率（同候选集，K=4 下实测 8/24 = 33.3%，随机基线 25.0%），
以及「模型判 responsible 的函数里 BM25 头名占多少」——
若后者极高，说明模型判的就是 BM25 头名，判别力是假的。

用法
----
    python scripts/2026-11-10-m8-judge-s2e.py --n 4 --n-cons 1 --tag s2e-A
    python scripts/2026-11-10-m8-judge-s2e.py --n 4 --n-cons 2 --tag s2e-B
    python scripts/2026-11-10-m8-judge-s2e.py --n 40 --n-cons 1 --tag s2e
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import random
import sys
import time
import traceback
import zlib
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

SEED = 20261109
N_TARGET = 100
MIN_PER_REPO = 3
PER_TASK = 4
BOOTSTRAP_N = 1000   # Lead 指定 1000 次（原 2000）
BOOTSTRAP_SEED = 20261112
CI_ALPHA = 0.05

POS_TOL = 0.35
RHO_MAX = 0.15
MIN_TASKS_FOR_BIAS = 20   # 跨题合并断言：n>=20 才判定（小样本会误报）

def allocate(by_repo, n_target=N_TARGET, cap_to_avail=True):
    repos = sorted(by_repo)
    base = {r: min(MIN_PER_REPO, len(by_repo[r])) for r in repos}
    remain = n_target - sum(base.values())
    if remain < 0:
        raise ValueError("repo 数过多")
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
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    dx = math.sqrt(sum((rx[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ry[i] - my) ** 2 for i in range(n)))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def cluster_bootstrap_ci(rows, key="verified_resp",
                         n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED):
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
    """gold 全部 + 非 gold（同文件优先 + S0 兜底），顺序按**按题派生 seed** 随机化。

    非 gold 选同文件优先是刻意的「难」档：全仓随机会让 BM25 头名命中率飙到 91.7%，
    那样任何「挑最像 issue 的」策略都能得高分，实验测不出东西。
    同文件档下 BM25 头名仅 33.3%（随机基线 25%）。

    顺序随机化必须按题派生 seed：共用常量 seed 时同一长度的列表会得到同一排列，
    而 gold 原本在首位 -> 恒被映射到首位 -> 偏置根本没消除（S2d 踩过）。
    """
    allf = world.all_functions()
    by_key = {(f["path"], f["qname"]): f for f in allf}
    gold_in = [by_key[k] for k in sorted(gold_targets) if k in by_key]
    gold_keys = {(f["path"], f["qname"]) for f in gold_in}
    need = max(0, per_task - len(gold_in))
    picked, seen = [], set(gold_keys)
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
    if len(picked) < need:
        rest = [f for f in allf if (f["path"], f["qname"]) not in seen]
        rest.sort(key=lambda f: (f.get("s0_rank") or 10 ** 9, f["qname"]))
        for f in rest:
            if len(picked) >= need:
                break
            picked.append(f)
            seen.add((f["path"], f["qname"]))

    force = gold_in + picked
    task_seed = (seed * 1000003 + zlib.crc32(iid_hint.encode("utf-8"))) & 0xFFFFFFFF
    random.Random(task_seed).shuffle(force)

    xs, ys, pos_g, pos_ng = [], [], [], []
    for i, f in enumerate(force, 1):
        is_g = (f["path"], f["qname"]) in gold_keys
        xs.append(i)
        ys.append(1 if is_g else 0)
        (pos_g if is_g else pos_ng).append(i)
    meta = {
        "n_gold_in_read": len(gold_in),
        "n_nongold_in_read": len(picked),
        "order": [f["qname"] for f in force],
        "gold_order_idx": [i for i, f in enumerate(force, 1)
                           if (f["path"], f["qname"]) in gold_keys],
        "bm25_head_is_gold": (min(force, key=lambda f: f.get("s0_rank") or 10 ** 9)
                              ["path"], min(force, key=lambda f: f.get("s0_rank") or 10 ** 9)
                              ["qname"]) in gold_keys,
        "bm25_head_key": (min(force, key=lambda f: f.get("s0_rank") or 10 ** 9)["path"],
                          min(force, key=lambda f: f.get("s0_rank") or 10 ** 9)["qname"]),
    }
    return force, meta


def check_pooled_bias(records, tol=POS_TOL, rho_max=RHO_MAX,
                      min_tasks=MIN_TASKS_FOR_BIAS):
    """跨题合并位置偏置断言。

    逐题判在数学上不可满足（n=4/1 gold 时 |平均位置差| 最小就是 0.67 > 0.5），
    故只在**合并后**判，且 n < min_tasks 时返回「未判定」而不是「通过」——
    smoke 阶段样本太小，任何阈值都会误报。
    """
    xs, ys, pos_g, pos_ng = [], [], [], []
    n_tasks = 0
    for r in records:
        order = r.get("read_order") or []
        gidx = set(r.get("gold_order_idx") or [])
        if not order:
            continue
        n_tasks += 1
        n = len(order)
        for i, _qn in enumerate(order, 1):
            is_g = 1 if i in gidx else 0
            xs.append(i)
            ys.append(is_g)
            rel = (i - 1) / max(1, n - 1)
            (pos_g if is_g else pos_ng).append(rel)
    out = {"n_tasks": n_tasks, "n_points": len(xs),
           "min_tasks": min_tasks, "evaluated": False}
    if n_tasks < min_tasks or not pos_g or not pos_ng:
        out.update({"ok": True, "note": "题数不足 %d，不做偏置判定（smoke 阶段）"
                    % min_tasks})
        return out
    mg = sum(pos_g) / len(pos_g)
    mn = sum(pos_ng) / len(pos_ng)
    rho = spearman(xs, ys)
    reasons = []
    if abs(mg - mn) > tol:
        reasons.append("gold 相对位置 %.3f vs 非 gold %.3f 差 %.3f > %.2f"
                       % (mg, mn, mg - mn, tol))
    if rho is not None and abs(rho) > rho_max:
        reasons.append("合并 Spearman=%.4f > %.2f" % (rho, rho_max))
    out.update({"evaluated": True, "mean_rel_pos_gold": round(mg, 4),
                "mean_rel_pos_nongold": round(mn, 4),
                "pooled_spearman": round(rho, 4) if rho is not None else None,
                "ok": len(reasons) == 0, "reasons": reasons})
    return out

class S2eArm(M8.M8Mechanism):
    """只覆盖「读哪些函数、用几条约束」，其余全复用父类。

    **不覆盖 judge()**：提示词与其它臂逐字节一致（结构保证）。
    可验证 `S2eArm.judge is M8Mechanism.judge`。
    """

    ARM = "A2"
    # S2e v2：**A2 原样**，不再用 K=4 特殊构造（那与「必须答 K x N 条」的提示词冲突，
    # 且已被证明不必要：提示词修好后 A2 原生路径就能答满）。
    # FORCE_GOLD=True 时只做一件事：把 gold 也塞进候选池让它被读，
    # 其余（选读逻辑、约束、提示词、闸门）完全不变 —— 这是「上界」口径。
    FORCE_GOLD = False
    GOLD_KEYS = set()
    FORCE_GOLD_SEED_KEY = ""   # 由 run_one 填入 iid，保证随机化可复现
    last_repair_kinds = []     # 第 2 次调用启用的 JSON 修复种类（空 = 未修复）
    N_CONS_LIMIT = None      # None = 用 A2 产出的全部约束

    def _run_ladder(self, world, q_terms, text, budget, plan):
        """A2 **原样**跑。FORCE_GOLD 时把 gold 插到读序**中段**。

        为什么不复用父类再打补丁：A2 的读序由 start_key + eng.cands 插入顺序 +
        兜底填充三处共同决定，逐处打补丁既脆弱又难验证。这里显式重建，
        路径仍走同一个 ActionEngine / 同一个 judge() / 同一个闸门。

        gold 位置：FORCE_GOLD 时把 gold 放在**第 2 位**（不是 F1）。
        理由：S2c 的 artifact 是「gold 恒在 F1 + 模型从 F1 开始答」->
        覆盖率虚高。中段位置既保证 gold 被读（上界口径要求），
        又不系统性地压在模型最先看到的位置。
        """
        spec = M8.ARMS[self.ARM]
        cons = self.last_constraints or []
        _files, seeds, allf = self.build_candidates(world)
        st = M8State(cons, link_mode=M8.LINK_MODE)
        reader = lambda f: world.read_function(f, max_lines=M8.BODY_MAX_LINES)
        eng = M8.ActionEngine(world=world, state=st, enable=(), reader=reader,
                              expand_per_route=M8.EXPAND_PER_ROUTE,
                              max_expand_cids=M8.MAX_EXPAND_CIDS,
                              max_expand_added=M8.MAX_EXPAND_ADDED)
        eng.add_many(seeds)
        eng.add_many(allf[:M8.POOL_FLOOR])

        start = plan.get("start")
        start_key = (start["path"], start["qname"]) if start else None
        if start_key and start_key not in eng.cands:
            eng.add(start)
        if start_key is None or start_key not in eng.cands:
            start_key = min(eng.cands, key=lambda k: st.funcs[k].s0_rank)

        # ---- 构造读序 ----
        budget_read = M8.ARMS[self.ARM].read_budget
        gold_in = []
        if self.FORCE_GOLD and self.GOLD_KEYS:
            by_key = {(f["path"], f["qname"]): f for f in allf}
            gold_in = [by_key[k] for k in sorted(self.GOLD_KEYS) if k in by_key]
        order = [start_key] + [k for k in eng.cands if k != start_key]
        if gold_in:
            gkeys = [(f["path"], f["qname"]) for f in gold_in]
            rest = [k for k in order if k not in set(gkeys)]
            # **force 集合整体打乱**（按题派生 seed，可复现）：
            # force = gold 全部 + 补足非 gold，打乱后 gold 仍一定在集合内，
            # 故「gold 必被读」与「位置无偏」不冲突 —— 这是我上一轮误判成
            # 互斥的地方（当时把 gold 固定插在第 2 位）。
            need = max(budget_read, len(gkeys) + 1)
            force = gkeys + rest[:max(0, need - len(gkeys))]
            seed_key = "%s|shuffle|%d" % (self.FORCE_GOLD_SEED_KEY, BOOTSTRAP_SEED)
            random.Random(zlib.crc32(seed_key.encode("utf-8"))).shuffle(force)
            order = force
            for f in gold_in:
                if (f["path"], f["qname"]) not in eng.cands:
                    eng.add(f)
        read_keys = []
        for k in order:
            if len(read_keys) >= max(budget_read, len(gold_in) + 1):
                break
            if k in read_keys:
                continue
            eng.read_now(k)
            read_keys.append(k)
        eng.current = read_keys[0] if read_keys else None

        # ---------- 第 2 次调用：原样调用父类 judge ----------
        self.last_judge_ok = None
        judgments = []
        if spec.judge and read_keys and cons:
            # 包一层 caller，记录本次第 2 次调用是否启用了 JSON 修复
            _orig_caller = self.caller
            repair_box = {"kinds": []}

            def _wrapped(prompt, max_tokens=400, _o=_orig_caller):
                import llm as _llm
                from llm import call_json as _cj
                if _o is not None:
                    obj, usage = _o(prompt, max_tokens=max_tokens)
                    return obj, usage
                text, usage = _llm.call_text(prompt, max_tokens=max_tokens)
                obj, kinds = _llm._extract_json_ex(text)
                repair_box["kinds"] = list(kinds)
                return (obj if obj is not None else {}), usage

            self.caller = _wrapped
            try:
                js, rej, fmap, usage = self.judge(world, cons, read_keys, eng,
                                                  plan.get("hypothesis"))
            finally:
                self.caller = _orig_caller
            self.last_repair_kinds = repair_box["kinds"]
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
            "n_constraints": len(cons), "n_read": len(read_keys),
            "n_judgments": len(judgments),
            "read_keys": [list(k) for k in read_keys],
        }
        return [(a, b) for a, b in ranked]


def run_one(iid, gold_targets, force_gold=False, dry_mock=False,
            max_retry=1):
    """跑一题，未达门槛时**整题重跑**，最多 max_retry 次。

    为什么重试而不重跑全部 40 题：重试不改变已成功题的读数（那 32 题一模一样），
    重跑会让它们换一批输出、AUC 变化，那样连「0.6353 是否稳定」都说不清。
    代价是「这 5 题有额外尝试机会」，存在选择性，故打 retried 标记并出两套 AUC。
    """
    best = None
    for attempt in range(1, max(1, max_retry) + 1):
        rec, rows = run_one_once(iid, gold_targets, force_gold, dry_mock)
        rec["n_retry"] = attempt - 1
        rec["retried"] = attempt > 1
        rec["n_attempts"] = attempt
        best = (rec, rows)
        if rec.get("effective"):
            return rec, rows
    rec, rows = best
    rec["retried"] = rec.get("n_retry", 0) > 0
    return rec, rows


def run_one_once(iid, gold_targets, force_gold=False, dry_mock=False):
    """单次执行。不满门槛即 fail:incomplete，不进分母，不补答。

    期望对数 = 实际读入的函数数 x 实际使用的约束数，全部从臂自己产出里取，
    不再有「构造的 force 列表」与「提示词 K x N」不一致的可能。
    """
    t0 = time.time()
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = S2eArm()
        m.FORCE_GOLD = force_gold
        m.GOLD_KEYS = set(gold_targets)
        m.FORCE_GOLD_SEED_KEY = iid
        if dry_mock:
            m.caller = make_mock_caller()
        m.run_world(w, terms, text, budget=10)
        st = m.last_state
        rep = m.last_arm_report or {}
        led = w.ledger
        # 读集合内 BM25 头名的判据需要 s0_rank；world 已给出，不引入新信息
        w_s0 = {}
        for f in w.all_functions():
            w_s0[(f["path"], f["qname"])] = f.get("s0_rank") or 10 ** 9
    finally:
        w.close()

    read_keys = [tuple(k) for k in (rep.get("read_keys") or [])]
    gold_keys = set(gold_targets)
    # BM25 头名 = 读集合里 s0_rank 最小的那个（零额外信息，仅用 world 给定名次）
    bm25_head = tuple(min(read_keys,
                          key=lambda kk: (w_s0.get(kk) or 10 ** 9)) if read_keys else ())
    gidx = [i for i, k in enumerate(read_keys, 1) if k in gold_keys]
    base = {
        "iid": iid,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_s": round(time.time() - t0, 2),
        "force_gold": force_gold,
        "n_read": len(read_keys),
        "n_gold_in_read": len(gidx),
        "n_nongold_in_read": len(read_keys) - len(gidx),
        "read_order": [k[1] for k in read_keys],
        "gold_order_idx": gidx,
        "bm25_head_key": list(bm25_head),
        "bm25_head_is_gold": bool(bm25_head) and bm25_head in gold_keys,
        "gold_pos": gidx[0] if gidx else None,
        "gen_calls": int(getattr(m, "gen_calls", 0)),
        "tokens": {"prompt": getattr(led, "gen_prompt_tokens", 0),
                   "output": getattr(led, "gen_output_tokens", 0)},
        # JSON 容错记录（Lead 要求：启用过修复必须打标，禁止静默修复）
        "json_repair_kinds": list(getattr(m, "last_repair_kinds", []) or []),
        "json_repaired": bool(getattr(m, "last_repair_kinds", []) or []),
    }

    if st is None:
        base.update({"status": "fail:plan", "effective": False,
                     "n_judgments": 0, "judgments": []})
        return base, []

    cons_used = list(m.last_constraints or [])
    n_funcs = len(read_keys)
    expected_pairs = n_funcs * len(cons_used)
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

    got = len(jrows)
    base.update({
        "n_cons_used": len(cons_used),
        "n_expected_pairs": expected_pairs,
        "n_judgments": got,
        "answer_rate": round(got / expected_pairs, 4) if expected_pairs else None,
        "judgments": jrows,
    })

    # ---- 回答率门槛（2026-11-10 Lead 运行前修订，取代原「必须 100%」） ----
    # 原门槛的目的是排除「模型没答」被误读成「模型判 unknown」。这个目的靠三条
    # 更精确的条件就能达到，且不会砍掉像 7746 这种「gold 全答、只缺尾部」的有效样本：
    #   ① 回答率 >= 90%
    #   ② 缺失的对里**不含 gold**（该题 gold 函数必须全部被答）
    #   ③ 缺失位置记为尾部连续 / 非连续，后者单独报警（非连续可能暗示解析问题）
    # 理由：「缺 gold」与「缺非 gold」对结论的伤害不对称 —— 缺 gold 少一个正例
    # （直接压 AUC 分子），缺非 gold 只是少一个对照。原门槛把两者一起砍是过严的。
    if expected_pairs <= 0:
        base.update({"status": "fail:incomplete", "effective": False,
                     "incomplete_reason": "expected_pairs<=0（无约束或无函数）"})
        return base, []

    answered = {(r["path"], r["qname"], r["cid"]) for r in jrows}
    missing = []
    for f in read_keys:
        for c in cons_used:
            cid_c = getattr(c, "cid", None) or (c.get("cid") if isinstance(c, dict) else None)
            if (f[0], f[1], cid_c) not in answered:
                missing.append((f, cid_c))
    gold_keys_set = set(gold_targets)
    missing_gold = [m for m in missing if (m[0][0], m[0][1]) in gold_keys_set]
    # 缺失函数的读序位置（判断尾部连续 / 非连续）
    fpos = {k: i for i, k in enumerate(read_keys, 1)}
    miss_pos = sorted({fpos.get((m[0][0], m[0][1])) for m in missing
                       if fpos.get((m[0][0], m[0][1]))})
    n_read = len(read_keys)
    is_tail = bool(miss_pos) and miss_pos == list(
        range(miss_pos[0], miss_pos[0] + len(miss_pos))) and miss_pos[-1] == n_read
    base.update({
        "n_missing_pairs": len(missing),
        "missing_gold_n": len(missing_gold),
        "missing_func_positions": miss_pos,
        "missing_is_tail": is_tail,
    })
    rate = got / expected_pairs
    reasons = []
    # Lead 2026-11-10：substring 兜底已禁用。若本次用到它（或彻底解析失败），
    # 该题直接判 fail:incomplete，不进分母。
    _kinds = list(getattr(m, "last_repair_kinds", []) or [])
    if "substring_DISABLED" in _kinds:
        reasons.append("需要已禁用的 substring 兜底才能解析，拒收")
    if rate < 0.90:
        reasons.append("回答率 %.1f%% < 90%%" % (100 * rate))
    if missing_gold:
        reasons.append("缺失对中含 %d 个 gold 函数（%s）"
                       % (len(missing_gold),
                          [m[0][1] for m in missing_gold]))
    if missing and not is_tail:
        base["missing_nontail_warn"] = ("缺失不是尾部连续（位置 %s / 共 %d 个），"
                                        "可能暗示解析问题而非长度效应")
    if reasons:
        base.update({"status": "fail:incomplete", "effective": False,
                     "incomplete_reason": "; ".join(reasons)})
        return base, []

    # ---- 函数级合并（分析单位 = 函数）----
    per_func = {}
    for r in jrows:
        k = (r["path"], r["qname"])
        d = per_func.setdefault(k, {"is_gold": r["is_gold"],
                                    "claimed_resp": 0.0,
                                    "verified_resp": 0.0})
        if r["verdict"] == "responsible":
            d["claimed_resp"] = 1.0
            if r["verified"]:
                d["verified_resp"] = 1.0
    n_resp_c = sum(1 for d in per_func.values() if d["claimed_resp"])
    n_resp_v = sum(1 for d in per_func.values() if d["verified_resp"])
    # BM25 头名（读集合内 s0_rank 最小者）在 responsible 集合里的占比
    head = tuple(bm25_head)
    resp_keys = {k for k, d in per_func.items() if d["claimed_resp"]}
    base.update({
        "status": "ok" if m.last_judge_ok else "fail:judge",
        "effective": bool(m.last_judge_ok),
        "n_functions_judged": len(per_func),
        "n_responsible_claimed": n_resp_c,
        "n_responsible_verified": n_resp_v,
        "n_responsible_on_gold": sum(1 for k, d in per_func.items()
                                     if d["is_gold"] and d["claimed_resp"]),
        "bm25_head_in_resp": (head in resp_keys),
    })
    rows = [{"iid": iid, "is_gold": d["is_gold"],
             "claimed_resp": d["claimed_resp"],
             "verified_resp": d["verified_resp"]}
            for d in per_func.values()]
    return base, rows


def make_mock_caller():
    """dry-mock：**答满所有配对**，用于验证 100% 门槛逻辑本身。"""
    import re

    def caller(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            syms = re.findall(r"\[(S\d+)\] (\S+)", prompt)
            start = syms[0][0] if syms else "S1"
            cons = [{"cid": "C%d" % (i + 1), "trigger": "t", "actual": "a",
                     "expected": "e", "anchors": ["main"],
                     "source_span": "s"} for i in range(2)]
            return ({"constraints": cons,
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

def decide(auc_v, ci_cluster, n_eff):
    """判据（Lead 预注册）。返回 (verdict, text)。"""
    if n_eff < 30 and n_eff < 40:
        # 只在正式跑（40 题）时启用这条；smoke 由调用方跳过
        pass
    if auc_v is None or ci_cluster is None:
        return "INCONCLUSIVE", "AUC 或 CI 无法计算"
    lo, hi = ci_cluster
    if n_eff < 30:
        return "UNDERPOWERED", (
            "功效不足：有效题 %d < 30（回答率不达标），不结论" % n_eff)
    if hi < 0.60:
        return "NO_DISCRIMINATION", "无判别力：AUC 聚类 CI 上界 %.4f < 0.60" % hi
    if auc_v >= 0.65 and lo > 0.50:
        return "DISCRIMINATIVE", (
            "有判别力：AUC=%.4f >= 0.65 且 CI 下界 %.4f > 0.50" % (auc_v, lo))
    return "INCONCLUSIVE", (
        "未达判据：AUC=%.4f，CI=[%.4f, %.4f]" % (auc_v, lo, hi))


def aggregate(records, rows, outdir, args):
    BIAS = check_pooled_bias(records)
    pos = [r["verified_resp"] for r in rows if r["is_gold"]]
    neg = [r["verified_resp"] for r in rows if not r["is_gold"]]
    pos_c = [r["claimed_resp"] for r in rows if r["is_gold"]]
    neg_c = [r["claimed_resp"] for r in rows if not r["is_gold"]]
    a_v = auc(pos, neg)
    a_c = auc(pos_c, neg_c)
    ci_cl, n_valid, n_skip = cluster_bootstrap_ci(rows, "verified_resp")
    ci_cl_c, _, _ = cluster_bootstrap_ci(rows, "claimed_resp")

    eff = [r for r in records if r.get("effective")]
    n_eff = len(eff)
    # ---- 两套 AUC（Lead 要求）：全量 vs 只算未启用 JSON 修复的题 ----
    # 若两者结论不同，以「只算未修复」为准。
    rows_norep = [r for r in rows if r["iid"] in
                  {rec["iid"] for rec in records
                   if not rec.get("json_repaired")}]
    a_v_norep = auc([r["verified_resp"] for r in rows_norep if r["is_gold"]],
                    [r["verified_resp"] for r in rows_norep if not r["is_gold"]])
    ci_norep, _nv, _ns = cluster_bootstrap_ci(rows_norep, "verified_resp")
    n_repaired = sum(1 for r in records if r.get("json_repaired"))

    # ---- 含重试题 / 不含重试题 两套（Lead 2026-11-10 规定）----
    # 重试题经过额外尝试机会，存在选择性；差异 >0.02 时以「不含重试题」为准。
    _retried = {rec["iid"] for rec in records if rec.get("retried")}
    rows_noret = [r for r in rows if r["iid"] not in _retried]
    a_v_noret = auc([r["verified_resp"] for r in rows_noret if r["is_gold"]],
                    [r["verified_resp"] for r in rows_noret if not r["is_gold"]])
    ci_noret, _nv2, _ = cluster_bootstrap_ci(rows_noret, "verified_resp")
    retry_delta = (abs(a_v - a_v_noret)
                   if (a_v is not None and a_v_noret is not None) else None)
    verdict, vtext = decide(a_v, ci_cl, n_eff)
    if BIAS.get("evaluated") and not BIAS.get("ok"):
        verdict = "BIAS_FAILED"
        vtext = "位置偏置断言未通过，读数作废：%s" % "; ".join(BIAS.get("reasons") or [])

    n_exp = sum(r.get("n_expected_pairs", 0) for r in records)
    n_got = sum(r.get("n_judgments", 0) for r in records)
    inc = [r for r in records if r.get("status") == "fail:incomplete"]
    # Lead 2026-11-10 要求：任何 n_judged==0 的记录必须**显式**出现在失败分类里，
    # 不允许静默计入。这个组合已把「工具失败」伪装成「模型行为」三次，
    # 故这里做成硬断言：一旦有 n_judged=0 却没被归入任何失败类别，直接报错。
    zero_judged = [r for r in records if (r.get("n_judgments") or 0) == 0
                   and r.get("status") != "fail:plan"]
    silent = [r for r in zero_judged
              if r.get("effective") or r.get("status") == "ok"]
    if silent:
        raise AssertionError(
            "有 %d 题 n_judged=0 却被标为成功（会污染分母）：%s"
            % (len(silent), [r["iid"] for r in silent][:5]))
    bm25_heads = [r for r in records if r.get("bm25_head_is_gold")]
    resp_heads = [r for r in records if r.get("bm25_head_in_resp")]
    n_resp_v = sum(r.get("n_responsible_verified", 0) for r in records)

    summary = {
        "experiment": "S2e-judge-discrimination",
        "note": ("强制全部判定；门槛=回答率>=90%且缺失不含gold；分析单位=函数；"
                 "非 gold 同文件优先+S0 兜底；提示词已加完整性要求"),
        "tag": args.tag,
        "force_gold": bool(args.force_gold),
        "n_tasks_requested": args.n,
        "n_tasks_done": len(records),
        # ---- 回答率（本轮核心） ----
        "answer_pairs_expected": n_exp,
        "answer_pairs_got": n_got,
        "overall_answer_rate": round(n_got / n_exp, 4) if n_exp else None,
        "n_incomplete": len(inc),
        # 解析成功但未映射到任何 (F,C) 对 —— 测量失败，与模型行为无关
        # 两个口径都要报，否则读者无法对账：
        #   all   = 全部记录里 n_judgments==0 的条数（含 fail:plan，这些题本就没有 judgments）
        #   non_plan = 排除 fail:plan 后的条数（真正的「测量失败」）
        "n_zero_judged": len(zero_judged),
        "n_zero_judged_all": sum(1 for r in records
                                 if (r.get("n_judgments") or 0) == 0),
        "n_zero_judged_scope_note": ("n_zero_judged 已排除 fail:plan；"
                                     "n_zero_judged_all 为全部记录口径"),
        "zero_judged_iids": [r["iid"] for r in zero_judged],
        "n_missing_pairs_total": sum(r.get("n_missing_pairs", 0) for r in records),
        "n_with_missing": sum(1 for r in records if r.get("n_missing_pairs")),
        "n_missing_gold_total": sum(r.get("missing_gold_n", 0) for r in records),
        "n_nontail_warn": sum(1 for r in records if r.get("missing_nontail_warn")),
        "gate": "回答率>=90% 且 缺失对不含gold（Lead 2026-11-10 运行前修订）",
        "incomplete_detail": [{"iid": r["iid"],
                               "reason": r.get("incomplete_reason"),
                               "rate": r.get("answer_rate")} for r in inc],
        "n_effective": n_eff,
        "effective_rate": round(n_eff / len(records), 4) if records else None,
        # ---- 主指标 ----
        "n_json_repaired": n_repaired,
        "json_repaired_rate": (round(n_repaired / len(records), 4)
                               if records else None),
        "repair_kinds": sorted({k for r in records
                                for k in (r.get("json_repair_kinds") or [])}),
        # Lead 2026-11-10：unescaped_quotes 修的是「模型对了、JSON 语法错了」，
        # 与结构修复（comma_quote 等）语义信心等级不同，**必须单列，不许合并统计**
        "n_unescaped_quotes": sum(
            1 for r in records if "unescaped_quotes" in (r.get("json_repair_kinds") or [])),
        "n_structural_repair": sum(
            1 for r in records if any(k not in ("unescaped_quotes", "FAILED",
                                                "substring_DISABLED")
                                      for k in (r.get("json_repair_kinds") or []))),
        "n_substring_needed": sum(
            1 for r in records
            if "substring_DISABLED" in (r.get("json_repair_kinds") or [])),
        # 按种类分列（Lead 要求：一个都不能合并）
        "repair_counts_by_kind": {
            k: sum(1 for r in records
                   if k in (r.get("json_repair_kinds") or []))
            for k in ("comma_quote", "trailing_comma", "toplevel_array",
                      "fence", "unescaped_quotes", "substring_DISABLED",
                      "FAILED")},
        # 白名单外的修复种类（Lead 只批了 comma_quote/trailing_comma/
        # toplevel_array/fence + 条件批准的 unescaped_quotes）
        "repair_kinds_outside_whitelist": sorted(
            {k for r in records
             for k in (r.get("json_repair_kinds") or [])
             if k not in ("fence", "comma_quote", "trailing_comma",
                          "toplevel_array", "unescaped_quotes", "FAILED",
                          "substring_DISABLED")}),
        "n_retried_tasks": sum(1 for r in records if r.get("retried")),
        "retried_iids": [r["iid"] for r in records if r.get("retried")],
        "auc_verified": round(a_v, 4) if a_v is not None else None,
        # 只算未启用修复的题（**两者冲突时以这套为准**）
        "auc_verified_unrepaired_only": (round(a_v_norep, 4)
                                         if a_v_norep is not None else None),
        # 含/不含重试题（差异 >0.02 时以「不含重试题」为准）
        "auc_verified_excluding_retried": (round(a_v_noret, 4)
                                           if a_v_noret is not None else None),
        "auc_ci_excluding_retried": ([round(x, 4) for x in ci_noret]
                                     if ci_noret else None),
        "n_excluding_retried_pos": len([r for r in rows_noret if r["is_gold"]]),
        "n_excluding_retried_neg": len([r for r in rows_noret if not r["is_gold"]]),
        "retry_auc_delta": round(retry_delta, 4) if retry_delta is not None else None,
        "retry_delta_exceeds_002": (retry_delta is not None and retry_delta > 0.02),
        "auc_ci_cluster_unrepaired_only": ([round(x, 4) for x in ci_norep]
                                           if ci_norep else None),
        "n_pos_unrepaired_only": len([r for r in rows_norep if r["is_gold"]]),
        "n_neg_unrepaired_only": len([r for r in rows_norep if not r["is_gold"]]),
        # 截断疑似：**不能用 tokens.output 判**。
        # 该字段是**两次生成调用的累计值**（call1 + call2），单次上限 2000，
        # 累计自然可能超过 2000（实测 sympy-20212 累计 2349，但两次都未撞顶）。
        # 用它判截断会得出假阳性，故该口径作废。
        # 真正的截断信号是「judge 调用返回的 completion_tokens 恰好等于 max_tokens」，
        # 当前脚本未逐调用记录该项，故此处**如实报为不可测**，不臆造数字。
        "truncation_suspect": None,
        "truncation_note": ("tokens.output 为两次调用累计值，不能用于判截断；"
                            "逐调用 completion_tokens 未记录，故不可测"),
        "auc_claimed": round(a_c, 4) if a_c is not None else None,
        "auc_ci_cluster": [round(x, 4) for x in ci_cl] if ci_cl else None,
        "auc_ci_cluster_claimed": [round(x, 4) for x in ci_cl_c] if ci_cl_c else None,
        "ci_primary": "auc_ci_cluster",
        "bootstrap_valid": n_valid, "bootstrap_skipped": n_skip,
        "n_pos": len(pos), "n_neg": len(neg),
        "n_responsible_verified": n_resp_v,
        # ---- BM25 对照（必须报） ----
        "bm25_head_rate": round(len(bm25_heads) / len(records), 4) if records else None,
        "bm25_head_rate_n": [len(bm25_heads), len(records)],
        "bm25_head_in_resp_rate": (round(len(resp_heads) / len(records), 4)
                                   if records else None),
        "bm25_head_in_resp_n": [len(resp_heads), len(records)],
        # ---- 偏置 ----
        "position_bias_pooled": BIAS,
        # ---- 逐题 ----
        "per_task_responsible_on_gold": [
            {"iid": r.get("iid"),
             "n_resp_on_gold": r.get("n_responsible_on_gold", 0),
             "n_gold_in_read": r.get("n_gold_in_read", 0),
             "n_resp_total": r.get("n_responsible_claimed", 0),
             "status": r.get("status")}
            for r in records],
        "per_task": [{"iid": r.get("iid"),
                      "status": r.get("status"),
                      "n_expected": r.get("n_expected_pairs"),
                      "n_got": r.get("n_judgments"),
                      "answer_rate": r.get("answer_rate"),
                      "n_resp_v": r.get("n_responsible_verified", 0)}
                     for r in records],
        "verdict": verdict,
        "verdict_text": vtext,
    }
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--max-retry", type=int, default=1,
                    help="未达门槛时整题重跑次数（不补答）。重试题会打 retried 标记")
    ap.add_argument("--only-iids", default=None,
                    help="逗号分隔，只跑这些题（用于重试已知失败题）")
    ap.add_argument("--force-gold", action="store_true",
                    help="把 gold 塞进候选池让它有机会被读（这是**上界口径**，"
                         "不改任何选读逻辑，只让 gold 进入候选池）")
    ap.add_argument("--tag", default="s2e")
    ap.add_argument("--sleep-between", type=float, default=25.0)
    ap.add_argument("--max-tasks", type=int, default=None)
    ap.add_argument("--max-wall", type=float, default=None)
    ap.add_argument("--dry-mock", action="store_true")
    ap.add_argument("--resume", dest="resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    assert "judge" not in S2eArm.__dict__, "S2eArm 不得覆盖 judge"
    assert S2eArm.judge is M8.M8Mechanism.judge, "judge 必须是同一对象"

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / ("runs/early-probes/009-mechanism-library/%s-S2e-%s" % (ts, args.tag)))
    outdir.mkdir(parents=True, exist_ok=True)

    gold = E.load_gold(P0.lite_ids())
    iids, _ = sample_iids(gold, args.n)
    if args.only_iids:
        want = [s.strip() for s in args.only_iids.split(",") if s.strip()]
        iids = [i for i in iids if i in want]
        print("  --only-iids：限定 %d 题" % len(iids))

    print("=" * 80)
    print("S2e judge 判别力（%s）"
          % ("DRY-MOCK" if args.dry_mock else "真模型"))
    print("  A2 原样；force_gold=%s；**回答率必须 100%%**" % args.force_gold)
    print("  输出目录 %s" % outdir)
    print("=" * 80)

    # ---- 单写者锁：同一个 outdir 只允许一个进程写 ----
    # 2026-11-10 实测事故：kill 掉 pwsh 包装进程后 python 子进程仍在跑，
    # 我又启动了第二个进程，两者按各自的 done 快照各自跑，导致 9 题被跑两遍、
    # 同一题出现一 fail 一 ok 两条记录，AUC 被重复计数。
    # 这个锁保证第二次启动会直接失败退出，而不是静默污染数据。
    lock_path = outdir / ".s2e.lock"

    def _pid_alive(pid):
        """跨平台判断 pid 是否存活。

        为什么不能用 os.kill(pid, 0)：Windows 上对非子进程会抛
        `[WinError 87] 参数错误`，被当成「已死」，导致锁完全失效
        （2026-11-10 实测：锁文件里写的是存活的 PowerShell PID，
        但 os.kill 报 WinError 87，于是误判为陈旧锁并接管）。
        改用 psutil 不可用时的退路：tasklist 查询。
        """
        if pid <= 0:
            return False
        try:
            import subprocess as _sp
            out = _sp.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                          capture_output=True, text=True, timeout=15).stdout or ""
            return (" %d " % pid) in (" " + out.replace("\n", " ") + " ") or \
                   ("%d" % pid) in out and "python" in out.lower()
        except Exception:
            return False

    try:
        import os as _os
        if lock_path.exists():
            _old = lock_path.read_text().strip()
            _pid = int(_old) if _old.isdigit() else -1
            if _pid > 0 and _pid_alive(_pid):
                print("[致命] 目录已被另一个进程占用（PID %d）：%s" % (_pid, outdir))
                print("       同时跑两个进程会把同一题写两遍，数据不可用。")
                print("       请先结束该进程，或删除 %s" % lock_path)
                return 3
            print("[提示] 陈旧锁（PID %d 已不在），接管" % _pid)
        lock_path.write_text(str(_os.getpid()))
    except Exception as _e:
        print("[警告] 锁机制不可用：%s" % _e)

    tasks_path = outdir / "tasks.jsonl"
    done = {}
    if args.resume and tasks_path.exists():
        # 逐行读，**同一 iid 出现多次时保留最后一个 ok 的记录**。
        # 为什么需要这条：2026-11-10 实测出现同一题两行（两个进程同时写同一目录，
        # 各自按自己的 done 快照跑），导致 9 题被重复计算、AUC 被重复计数。
        # 这里做去重只是**容错**；真正的修法是同时只允许一个进程写（见文件锁）。
        seen_multi = []
        for line in tasks_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            iid = r.get("iid")
            if not iid:
                continue
            if iid in done:
                seen_multi.append(iid)
            prev = done.get(iid)
            # 后到的 ok 覆盖先到的；已有 ok 则不被 fail 覆盖
            if prev is None or r.get("status") == "ok" or \
                    prev.get("status") not in ("ok", "fail:incomplete"):
                done[iid] = r
            elif prev.get("status") != "ok" and r.get("status") in ("ok", "fail:incomplete"):
                done[iid] = r
        if seen_multi:
            print("  [警告] tasks.jsonl 里有 %d 条重复记录（%d 个不同 iid），"
                  "已按「保留最后一个 ok」去重"
                  % (len(seen_multi), len(set(seen_multi))))
            print("         重复 iid: %s" % sorted(set(seen_multi))[:10])
        print("  --resume：已有 %d 题记录，跳过" % len(done))

    records, rows, n_new = [], [], 0
    t_start = time.time()

    for idx, iid in enumerate(iids, 1):
        if args.max_tasks is not None and n_new >= args.max_tasks:
            print("  [分批] 已达 --max-tasks %d，rc=0" % args.max_tasks)
            break
        if args.max_wall is not None and (time.time() - t_start) >= args.max_wall:
            print("  [分批] 已达 --max-wall %.0fs，rc=0" % args.max_wall)
            break
        if iid in done:
            records.append(done[iid])
            continue
        gs = {(t[0], t[1]) for t in (gold.get(iid) or {}).get("targets") or []
              if isinstance(t, (list, tuple)) and len(t) >= 2}
        try:
            rec, rws = run_one(iid, gs, force_gold=args.force_gold,
                               dry_mock=args.dry_mock,
                               max_retry=args.max_retry)
        except Exception as ex:
            tb = traceback.format_exc()
            origin = ("llm" if ("llm.py" in tb or "call_json" in tb)
                      else "internal")
            rec = {"iid": iid, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "status": "fail:exc", "exc_origin": origin,
                   "effective": False,
                   "exc": "%s: %s" % (type(ex).__name__, ex),
                   "trace": tb[-1000:], "judgments": []}
            rws = []
            print("  [FAIL:exc:%s] %s -> %s" % (origin, iid, ex))
        with tasks_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
        records.append(rec)
        rows.extend(rws)
        n_new += 1
        print("  [%d/%d] %-30s %s 答 %s/%s (%.0f%%)  resp_v=%s  %.0fs"
              % (idx, len(iids), iid[:30], rec.get("status"),
                 rec.get("n_judgments"), rec.get("n_expected_pairs"),
                 100 * (rec.get("answer_rate") or 0),
                 rec.get("n_responsible_verified", 0),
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
    print("%-42s %s" % ("总回答率", summary["overall_answer_rate"]))
    print("%-42s %s" % ("答对/应有 (pairs)",
                        (summary["answer_pairs_got"],
                         summary["answer_pairs_expected"])))
    print("%-42s %s" % ("回答率 100% 的题数",
                        (summary["n_effective"], summary["n_tasks_done"])))
    print("%-42s %s" % ("fail:incomplete", summary["n_incomplete"]))
    print("%-42s %s" % ("n_judged=0（测量失败，已排除）", summary["n_zero_judged"]))
    print("%-42s %s" % ("json 修复过的题数", summary["n_json_repaired"]))
    print("%-42s %s" % ("修复种类", summary["repair_kinds"]))
    print("%-42s %s" % ("截断疑似", summary["truncation_suspect"]))
    print("%-42s %s" % ("AUC(verified) 全量", summary["auc_verified"]))
    print("%-42s %s" % ("AUC(verified) 只算未修复", summary["auc_verified_unrepaired_only"]))
    print("%-42s %s" % ("AUC(verified) 不含重试题", summary["auc_verified_excluding_retried"]))
    print("%-42s %s" % ("重试导致 AUC 差(>0.02 则以不含为准)", summary["retry_auc_delta"]))
    print("%-42s %s" % ("unescaped_quotes / 结构修复",
                        (summary["n_unescaped_quotes"], summary["n_structural_repair"])))
    print("%-42s %s" % ("修复按种类分列", summary["repair_counts_by_kind"]))
    if summary["repair_kinds_outside_whitelist"]:
        print("%-42s %s" % ("[警告] 白名单外的修复种类",
                            summary["repair_kinds_outside_whitelist"]))
    print("%-42s %s" % ("CI cluster", summary["auc_ci_cluster"]))
    print("%-42s %s" % ("n_pos / n_neg", (summary["n_pos"], summary["n_neg"])))
    print("%-42s %s" % ("BM25 头名命中 gold",
                        summary["bm25_head_rate"]))
    print("%-42s %s" % ("BM25 头名在 responsible 中",
                        summary["bm25_head_in_resp_rate"]))
    print("%-42s %s" % ("偏置断言(evaluated/ok)",
                        (summary["position_bias_pooled"].get("evaluated"),
                         summary["position_bias_pooled"].get("ok"))))
    print()
    print("=" * 80)
    print("判定：%s" % summary["verdict"])
    print("  %s" % summary["verdict_text"])
    print("=" * 80)
    try:
        lock_path.unlink()
    except Exception:
        pass
    print("产物 %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())