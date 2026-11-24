"""S2c judge 判别力**上界**测试：gold 强制可见时，`responsible` 会不会更多落在 gold 上。

这不是 S2，是「判断这一环的天花板」测量。

为什么这是上界，以及它为什么能防自欺
------------------------------------
把 gold 直接递到模型手上，是所有「让 gold 更容易被判到」的改进（更好的选读、更多轮数、
更精细的动作规则）的共同上限。若递到手上模型都分不出，那后面全部路线都不可能有用——
**这一条负结论可一次性排除整条闭环**。反之若有判别力，问题就明确在读选择，S2 才值得跑。

为什么不测「能否产出非零 responsible」
------------------------------------
那个可以作弊：把提示词改强硬一点，模型就会答 responsible，但未必指向 gold，
于是得到「产出率上来了」的假好消息，烧 3 小时跑 S2 后发现 AUC 还是 0.5。
故本脚本只测 **responsible 对 gold 的判别力（AUC）与 lift**。

已实测背景（Lead 与 implementer，不要重复验证）
------------------------------------------------
- A2 在 astropy__astropy-12907 上 18/18 判 unknown；该题读到的 6 个函数**不含 gold**。
- Lead 手工把 gold `_cstack` 强制放进已读集合、其余条件完全相同：**仍判 unknown**。
- 但 `_cstack` 源码看上去是对的，故单题不能判决模型能力，需要多题统计。

**提示词一个字都不许改。** 本脚本完全复用 M8Mechanism.judge()，
只替换「读哪些函数」这一步——那是唯一被刻意改变的变量。

判据（Lead 预注册，写死，不许看到结果再解释）
------------------------------------------------
  responsible 总触发 < 3            -> 判断无产出，先改提示词，S2 不跑
  触发 >= 3 且 AUC(verified) <= 0.60 -> 判断无判别力，闭环当前模型不成立，S2 不必跑
  触发 >= 3 且 AUC(verified) >= 0.70 -> 有判别力，问题在读选择，S2 值得跑
  其余                                -> 边缘，扩到 24 题再判

用法
----
    python scripts/2026-11-10-m8-judge-ceiling.py --n 1 --tag ceiling-smoke
    python scripts/2026-11-10-m8-judge-ceiling.py --n 12 --tag ceiling --sleep-between 25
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

# ---- 抽样常量：与 sample100 完全一致（同一 seed 同一规则） ----
SEED = 20261109
N_TARGET = 100
MIN_PER_REPO = 3

BOOTSTRAP_N = 1000
BOOTSTRAP_SEED = 20261110
CI_ALPHA = 0.05
PER_TASK_DEFAULT = 6     # 每题读几个函数（gold 优先，其余补非 gold）


def allocate(by_repo, n_target=N_TARGET, cap_to_avail=True):
    """与 S2 / sample60 一致的配额分配（含 capped + 顺延，见 task-10 记录）。"""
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
    """Mann-Whitney 秩和 AUC，允许并列（并列取平均秩）。同 S2 的实现。"""
    if not pos or not neg:
        return None
    allv = [(s, 1) for s in pos] + [(s, 0) for s in neg]
    allv.sort()
    rank_sum = 0.0
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            if allv[k][1] == 1:
                rank_sum += avg_rank
        i = j + 1
    n1, n2 = len(pos), len(neg)
    return (rank_sum - n1 * (n1 + 1) / 2.0) / (n1 * n2)


def hanley_mcneil_ci(pos, neg):
    """Hanley-McNeil SE 与正态 CI（保留以便与 S1f 功效表对齐，非主 CI）。"""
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


def cluster_bootstrap_ci(rows, score_key=
        "verified_resp", n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED):
    """按题聚类 bootstrap（主 CI）。同一题的函数不独立，重采样单位是题不是函数。"""
    by_task = collections.defaultdict(list)
    for r in rows:
        by_task[r["iid"]].append(r)
    iids = sorted(by_task)
    if not iids:
        return None, 0, 0
    rng = random.Random(seed)
    vals, n_skip = [], 0
    for _ in range(n_boot):
        pick = [rng.choice(iids) for _ in range(len(iids))]
        pos, neg = [], []
        for iid in pick:
            for r in by_task[iid]:
                (pos if r["is_gold"] else neg).append(r[score_key])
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

class CeilingArm(M8.M8Mechanism):
    """只覆盖「读哪些函数」，其余（call1 / judge / 闸门 / 解析）全部复用父类。

    为什么要子类化而不是重写流程：task 要求「同一提示词、同一闸门、同一
    parse_judgments」。复制一份流程就等于复制了一份漂移风险；继承后只要不覆盖
    judge()，提示词就**必然**与 A2 逐字节一致，这是结构性保证而不是承诺。
    """

    FORCE_READ = []      # [(path, qname)]，由脚本每题填

    def _run_ladder(self, world, q_terms, text, budget, plan):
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

        # 把强制读集合加进候选池，并读满。**不走动作引擎的选读逻辑。**
        for f in self.FORCE_READ:
            eng.add(f)
        read_keys = []
        for f in self.FORCE_READ:
            k = (f["path"], f["qname"])
            if k in eng.read_keys:
                continue
            eng.read_now(k)
            read_keys.append(k)
        read_keys = list(eng.read_seq)
        eng.current = read_keys[0] if read_keys else None

        # ---------- 第 2 次调用：**原样调用父类 judge** ----------
        self.last_judge_ok = None
        judgments = []
        if spec.judge and read_keys:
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
            "ranked": [[p2, q2] for p2, q2 in ranked],
        }
        return [(p2, q2) for p2, q2 in ranked]


    ARM = "A2"

def run_one(iid, gold_targets, per_task, dry_mock=False):
    """跑一题：call1 拿约束 -> 强制读入 gold + 非 gold 补足 -> 原样 judge。"""
    t0 = time.time()
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        allf = w.all_functions()
        by_key = {(f["path"], f["qname"]): f for f in allf}

        # ---- 构造强制读集合：gold 全部 + 从 S0 序补足非 gold ----
        gold_in_read = [by_key[k] for k in sorted(gold_targets) if k in by_key]
        n_gold_missing = sum(1 for k in gold_targets if k not in by_key)
        gold_keys = {(f["path"], f["qname"]) for f in gold_in_read}
        nongold = [f for f in allf
                   if (f["path"], f["qname"]) not in gold_keys]
        nongold.sort(key=lambda f: f.get("s0_rank") or 10 ** 9)
        need = max(0, per_task - len(gold_in_read))
        nongold_in_read = nongold[:need]
        force = gold_in_read + nongold_in_read

        m = CeilingArm()
        m.FORCE_READ = force
        if dry_mock:
            m.caller = make_mock_caller()
        m.run_world(w, terms, text, budget=max(10, len(force)))
        st = m.last_state
        rep = m.last_arm_report or {}
        led = w.ledger
    finally:
        w.close()

    if st is None:
        return {"iid": iid, "status": "fail:plan", "effective": False,
                "wall_s": round(time.time() - t0, 2),
                "n_gold_in_read": 0, "n_nongold_in_read": 0,
                "n_gold_total": len(gold_targets), "judgments": []}, []

    judg_rows = []
    n_resp_c = n_resp_v = n_resp_gold = n_resp_notgold = 0
    for j in getattr(m, "last_judgments", None) or []:
        f = j["func"]
        key = (f["path"], f["qname"])
        is_gold = key in gold_targets
        fs = st.funcs.get(key)
        verified = bool(fs and j["cid"] in fs.verified.get(j["verdict"], set()))
        reason = None
        for d in (st.downgraded or []):
            if (d.get("path") == key[0] and d.get("qname") == key[1]
                    and d.get("cid") == j["cid"]):
                reason = d.get("reason")
                break
        v = j["verdict"]
        if v == "responsible":
            n_resp_c += 1
            if is_gold:
                n_resp_gold += 1
            else:
                n_resp_notgold += 1
            if verified:
                n_resp_v += 1
        judg_rows.append({
            "qname": key[1], "path": key[0], "is_gold": is_gold,
            "cid": j["cid"], "verdict": v, "verified": verified,
            "gate_reason": reason,
        })

    n_tot = len(force)
    n_g = len(gold_in_read)
    rec = {
        "iid": iid,
        "status": "ok",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_s": round(time.time() - t0, 2),
        "n_gold_in_read": n_g,
        "n_nongold_in_read": len(nongold_in_read),
        "n_gold_total": len(gold_targets),
        "n_gold_missing_from_world": n_gold_missing,
        "n_responsible_claimed": n_resp_c,
        "n_responsible_verified": n_resp_v,
        "n_responsible_on_gold": n_resp_gold,
        "n_responsible_not_gold": n_resp_notgold,
        "n_judgments": len(judg_rows),
        "base_rate": round(n_g / n_tot, 4) if n_tot else None,
        "gen_calls": int(getattr(m, "gen_calls", 0)),
        "tokens": {"prompt": getattr(led, "gen_prompt_tokens", 0),
                   "output": getattr(led, "gen_output_tokens", 0)},
        "judgments": judg_rows,
        "effective": True,
    }

    # 进 AUC 的行：被判定过的函数（每函数取「是否有 verified responsible」）
    per_func = {}
    for r in judg_rows:
        k = (r["path"], r["qname"])
        d = per_func.setdefault(k, {"is_gold": r["is_gold"],
                                    "verified_resp": 0.0,
                                    "claimed_resp": 0.0})
        if r["verdict"] == "responsible":
            d["claimed_resp"] = 1.0
            if r["verified"]:
                d["verified_resp"] = 1.0
    rows = [{"iid": iid, "is_gold": d["is_gold"],
             "verified_resp": d["verified_resp"],
             "claimed_resp": d["claimed_resp"]}
            for d in per_func.values()]
    return rec, rows


def make_mock_caller():
    """dry-mock 用：不调 API，按固定规则给 responsible，验证链路与聚合。"""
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
        for fk, _pp in sorted(fmap.items()):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in cmap:
                js.append({"f": fk, "c": ck,
                           "verdict": "responsible" if ev else "unknown",
                           "evidence": ev})
        return ({"judgments": js}, {})
    return caller

def aggregate(records, rows, outdir, args):
    """唯一接触 gold 的地方。算 AUC / lift / 判据。"""
    pos = [r["verified_resp"] for r in rows if r["is_gold"]]
    neg = [r["verified_resp"] for r in rows if not r["is_gold"]]
    pos_c = [r["claimed_resp"] for r in rows if r["is_gold"]]
    neg_c = [r["claimed_resp"] for r in rows if not r["is_gold"]]
    a_v = auc(pos, neg)
    a_c = auc(pos_c, neg_c)
    ci = {}
    for tag, key in (("verified", "verified_resp"), ("claimed", "claimed_resp")):
        se, ci_hm = hanley_mcneil_ci(
            [r[key] for r in rows if r["is_gold"]],
            [r[key] for r in rows if not r["is_gold"]])
        ci_cb, n_valid, n_skip = cluster_bootstrap_ci(rows, score_key=key)
        ci[tag] = {"se_hm": round(se, 4) if se else None,
                   "ci_hm": [round(x, 4) for x in ci_hm] if ci_hm else None,
                   "ci_cluster": [round(x, 4) for x in ci_cb] if ci_cb else None,
                   "bootstrap_valid": n_valid,
                   "bootstrap_skipped": n_skip}

    n_trig_c = sum(r.get("n_responsible_claimed", 0) for r in records)
    n_trig_v = sum(r.get("n_responsible_verified", 0) for r in records)
    n_judged = sum(r.get("n_judgments", 0) for r in records)
    g_read = sum(r.get("n_gold_in_read", 0) for r in records)
    ng_read = sum(r.get("n_nongold_in_read", 0) for r in records)
    on_gold = sum(r.get("n_responsible_on_gold", 0) for r in records)
    not_gold = sum(r.get("n_responsible_not_gold", 0) for r in records)
    p_g = (on_gold / g_read) if g_read else None
    p_ng = (not_gold / ng_read) if ng_read else None
    lift = (p_g / p_ng) if (p_g is not None and p_ng) else None
    base_rates = [r["base_rate"] for r in records
                  if r.get("base_rate") is not None]
    base_rate_mean = (sum(base_rates) / len(base_rates)) if base_rates else None

    # ---- 判据（Lead 预注册，写死，不许看到结果再解释） ----
    trigger_total = n_trig_c
    if trigger_total < 3:
        verdict = "NO_OUTPUT"
        verdict_text = ("判断无产出（responsible 总触发 %d < 3）："
                        "先改提示词，S2 不跑" % trigger_total)
    elif a_v is None:
        verdict = "UNDEFINED"
        verdict_text = "AUC 无定义（正例或负例为空），按边缘处理"
    elif a_v <= 0.60:
        verdict = "NO_DISCRIMINATION"
        verdict_text = ("判断无判别力（AUC=%.4f <= 0.60）：递到手上都分不出，"
                        "闭环在当前模型上不成立，S2 不必跑" % a_v)
    elif a_v >= 0.70:
        verdict = "DISCRIMINATIVE"
        verdict_text = ("判断有判别力（AUC=%.4f >= 0.70）："
                        "问题在读选择，S2 值得跑" % a_v)
    else:
        verdict = "MARGINAL"
        verdict_text = "边缘（AUC=%.4f）：扩到 24 题再判" % a_v

    summary = {
        "experiment": "S2c-judge-ceiling",
        "note": "gold 强制可见的**上界**测试，不是 S2 真实管线",
        "tag": args.tag,
        "n_tasks_requested": args.n,
        "n_tasks_done": len(records),
        "per_task": args.per_task,
        "seed_sample": SEED, "seed_bootstrap": BOOTSTRAP_SEED,
        "bootstrap_n": BOOTSTRAP_N,
        "cand_mode": M8.CAND_MODE,
        "prompt_unchanged": True,
        "auc_verified": round(a_v, 4) if a_v is not None else None,
        "auc_claimed": round(a_c, 4) if a_c is not None else None,
        "ci_verified": ci["verified"],
        "ci_claimed": ci["claimed"],
        "ci_primary": "ci_verified.ci_cluster",
        "responsible_trigger_total_claimed": n_trig_c,
        "responsible_trigger_total_verified": n_trig_v,
        "responsible_rate_claimed": (round(n_trig_c / n_judged, 4)
                                     if n_judged else None),
        "responsible_rate_verified": (round(n_trig_v / n_judged, 4)
                                      if n_judged else None),
        "n_judgments_total": n_judged,
        "p_R_given_gold": round(p_g, 4) if p_g is not None else None,
        "p_R_given_nongold": round(p_ng, 4) if p_ng is not None else None,
        "lift": round(lift, 4) if lift is not None else None,
        "basis_gold_share": round(g_read / max(1, g_read + ng_read), 4),
        "base_rate_mean": round(base_rate_mean, 4) if base_rate_mean else None,
        "n_gold_in_read_total": g_read,
        "n_nongold_in_read_total": ng_read,
        "n_resp_on_gold_total": on_gold,
        "n_resp_not_gold_total": not_gold,
        "effective_n": sum(1 for r in records if r.get("effective")),
        # 逐题触发列表：Lead 要看的第 4 个数。
        # 判据「总触发 < 3」是 12 题合并门槛，不是单题门槛；但若 12 题里
        # 只有 1-2 题有触发，那种极度偏斜比总数为 0 更能说明
        # 「responsible 判据（局部可判）与 gold 口径（补丁最小符号）系统性错配」。
        "per_task_responsible": [
            {"iid": r.get("iid"),
             "n_resp_claimed": r.get("n_responsible_claimed", 0),
             "n_resp_verified": r.get("n_responsible_verified", 0),
             "n_resp_on_gold": r.get("n_responsible_on_gold", 0),
             "n_gold_in_read": r.get("n_gold_in_read", 0),
             "n_judgments": r.get("n_judgments", 0),
             "status": r.get("status")}
            for r in records],
        "n_tasks_with_trigger": sum(
            1 for r in records if r.get("n_responsible_claimed", 0) > 0),
        "verdict": verdict,
        "verdict_text": verdict_text,
    }
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--per-task", type=int, default=PER_TASK_DEFAULT,
                    help="每题读几个函数：gold 全部优先，其余从 S0 序补非 gold")
    ap.add_argument("--tag", default="ceiling")
    ap.add_argument("--sleep-between", type=float, default=25.0)
    ap.add_argument("--max-tasks", type=int, default=None)
    ap.add_argument("--max-wall", type=float, default=None)
    ap.add_argument("--dry-mock", action="store_true",
                    help="用假 caller，不调 API")
    ap.add_argument("--resume", dest="resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / ("runs/early-probes/009-mechanism-library/%s-S2c-ceiling-%s"
                % (ts, args.tag)))
    outdir.mkdir(parents=True, exist_ok=True)

    gold = E.load_gold(P0.lite_ids())
    iids, alloc = sample_iids(gold, args.n)

    print("=" * 78)
    print("S2c judge 判别力上界（%s）"
          % ("DRY-MOCK 不调 API" if args.dry_mock else "真模型"))
    print("  gold 强制可见；提示词未改；每题 %d 个函数" % args.per_task)
    print("  输出目录 %s" % outdir)
    print("=" * 78)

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

    records, rows = [], []
    t_start = time.time()
    cum_tokens = 0
    n_new = 0

    for idx, iid in enumerate(iids, 1):
        if args.max_tasks is not None and n_new >= args.max_tasks:
            print("  [分批] 已达 --max-tasks %d，正常退出 rc=0，可 --resume 续跑"
                  % args.max_tasks)
            break
        if args.max_wall is not None and (time.time() - t_start) >= args.max_wall:
            print("  [分批] 已达 --max-wall %.0fs，正常退出 rc=0，可 --resume 续跑"
                  % args.max_wall)
            break
        if iid in done:
            records.append(done[iid])
            continue

        gs = {(t[0], t[1]) for t in (gold.get(iid) or {}).get("targets") or []
              if isinstance(t, (list, tuple)) and len(t) >= 2}
        try:
            rec, rws = run_one(iid, gs, args.per_task, dry_mock=args.dry_mock)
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
            print("  [%d/%d] %s  gold_in_read=%d nongold=%d  judged=%d  "
                  "resp(c/v)=%d/%d  on_gold=%d  %.0fs"
                  % (idx, len(iids), iid[:34], rec["n_gold_in_read"],
                     rec["n_nongold_in_read"], rec["n_judgments"],
                     rec["n_responsible_claimed"],
                     rec["n_responsible_verified"],
                     rec["n_responsible_on_gold"], rec["wall_s"]))

        if args.sleep_between and n_new > 0 and idx < len(iids):
            time.sleep(args.sleep_between)

    # resume：从已完成记录的 judgments 重建 rows
    if done:
        rows = []
        for rec in records:
            if not rec.get("effective"):
                continue
            per_func = {}
            for r in rec.get("judgments") or []:
                k = (r["path"], r["qname"])
                d = per_func.setdefault(k, {"is_gold": r["is_gold"],
                                            "verified_resp": 0.0,
                                            "claimed_resp": 0.0})
                if r["verdict"] == "responsible":
                    d["claimed_resp"] = 1.0
                    if r["verified"]:
                        d["verified_resp"] = 1.0
            for d in per_func.values():
                rows.append({"iid": rec["iid"], "is_gold": d["is_gold"],
                             "verified_resp": d["verified_resp"],
                             "claimed_resp": d["claimed_resp"]})

    ok_recs = [r for r in records if r.get("status") == "ok"]
    summary = aggregate(records, rows, outdir, args)

    print()
    print("%-38s %s" % ("AUC(verified responsible)", summary["auc_verified"]))
    print("%-38s %s" % ("AUC(claimed responsible)", summary["auc_claimed"]))
    print("%-38s %s" % ("CI(cluster) verified",
                        summary["ci_verified"]["ci_cluster"]))
    print("%-38s %s" % ("responsible 触发总数 (claimed/verified)",
                        (summary["responsible_trigger_total_claimed"],
                         summary["responsible_trigger_total_verified"])))
    print("%-38s %s" % ("responsible 触发率 (claimed/verified)",
                        (summary["responsible_rate_claimed"],
                         summary["responsible_rate_verified"])))
    print("%-38s %s" % ("p(R|gold) / p(R|nongold)",
                        (summary["p_R_given_gold"],
                         summary["p_R_given_nongold"])))
    print("%-38s %s" % ("lift", summary["lift"]))
    print("%-38s %s" % ("gold 在读集合的基础占比",
                        summary["basis_gold_share"]))
    print("%-38s %s" % ("gold_in_read / nongold_in_read",
                        "%s / %s" % (summary["n_gold_in_read_total"],
                                     summary["n_nongold_in_read_total"])))
    print()
    print("=" * 78)
    print("判定：%s" % summary["verdict"])
    print("  %s" % summary["verdict_text"])
    print("=" * 78)

    if ok_recs and args.n <= 3:
        r0 = ok_recs[0]
        print()
        print("--- 第 1 题明细 ---")
        print("  iid                 %s" % r0["iid"])
        print("  n_gold_total        %s" % r0["n_gold_total"])
        print("  n_gold_in_read      %s   <- 必须等于 n_gold_total"
              % r0["n_gold_in_read"])
        print("  n_nongold_in_read   %s" % r0["n_nongold_in_read"])
        print("  n_judgments         %s" % r0["n_judgments"])
        print("  responsible c/v/on_gold  %s / %s / %s"
              % (r0["n_responsible_claimed"], r0["n_responsible_verified"],
                 r0["n_responsible_on_gold"]))
        print("  tokens              %s" % (r0.get("tokens"),))
        print("  wall_s              %s" % r0["wall_s"])
        for j in (r0["judgments"] or [])[:8]:
            print("    %-34s gold=%-5s %s %s"
                  % (j["qname"][:34], j["is_gold"], j["verdict"],
                     "verified" if j["verified"] else ""))

    print()
    print("产物 %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())