"""S2 真模型判别力实验：`responsible` 判断对 gold 的 AUC（100 题 / A2 臂）。

为什么这是最后一关
------------------
S1c–S1g 全部是零调用门槛，全部未过，根因是**issue 派生信号与 BM25 同源**：
锚点来自 issue 文本，BM25 也基于 issue 文本，故「候选与约束有关」与
「候选与 issue 相似」在信息源上是同一件事。实测佐证：词面路与 BM25 的
Spearman 0.93–1.00；S1e 的 gold 捕获 bm25 17 / struct_only 16 / three_way 17。

`responsible` / `not_responsible` 是唯一**不来自 issue 文本**的转向依据——
它由模型读过函数体后产生。所以它的判别力决定整条「读—判—选」闭环是否成立。

杠杆核算（S1f，scripts/2026-11-09-m8-responsible-power.py）：
  40 题可检出 AUC 下界 0.699；100 题 0.625。故题数必须是 100。

本脚本的测量口径
----------------
分析单位 = **已读且被判过**的函数。is_gold = (path, qname) 属于该题 gold 的
S1 口径 targets。score = 是否被判 responsible（过闸后的 verified 版本为主指标）。
AUC 用 Mann-Whitney 秩和（允许并列），实现复制自
scripts/2026-11-09-m8-responsible-power.py 的 auc()，规则一致。

**置信区间（Lead 2026-11-10 补充要求）**：
  主 CI = 按题聚类的 bootstrap（按 iid 有放回重采 BOOTSTRAP_N 次）。
  理由：分析单位是 (题, 函数)，但同一题的 gold 函数不独立（受同一段 issue 影响），
  把几百个函数当独立样本会让 CI 偏窄。
  同时保留 Hanley-McNeil 正态 CI（字段 auc_ci_hm），便于与 S1f 的功效表对齐。
  **以 auc_ci_cluster 为准。** 重采后正例为 0 的批次跳过并计入 bootstrap_valid_draws。

gold 隔离
---------
gold 只出现在 main() 的聚合段（auc 计算处）。机制侧零 gold 可见：
m.caller 保持 None，走 llm.call_json 真调用；没有任何 stub 能看到 gold。

抽样规则
--------
**复制自 scripts/2026-11-09-sample60.py，规则一致，仅 N_TARGET 由 60 改为 100。**
（seed=20261109、每 repo 保底 MIN_PER_REPO=3、剩余按可用题数比例、最大余数法取整、
repo 内 random.Random(SEED).sample、抽完排序。）

注意：因 RNG 被 12 个 repo 共用同一条流，改 N_TARGET 会改变各 repo 的配额，
故 **sample100 不是 sample60 的超集**。这是复制规则的必然后果，不是 bug。

用法
----
    python scripts/2026-11-09-m8-responsible-real.py --n 3 --dry-mock   # 自测，不调 API
    python scripts/2026-11-09-m8-responsible-real.py --n 100            # 正式（等 Lead say go）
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

# ---------------------------------------------------------------- 抽样常量
# 全部复制自 scripts/2026-11-09-sample60.py，唯 N_TARGET 不同（60 -> 100）
SEED = 20261109
N_TARGET = 100
MIN_PER_REPO = 3

# ---------------------------------------------------------------- 统计常量
BOOTSTRAP_N = 1000
BOOTSTRAP_SEED = 20261110
CI_ALPHA = 0.05


def allocate(by_repo, n_target=N_TARGET, cap_to_avail=True):
    """按 repo 配额（保底 + 比例 + 最大余数法）。复制自 sample60，规则一致。

    **N_TARGET=100 时原规则不可行**（实测）：保底 3 之后按比例分配，
    pallets 只有 3 题却分到 4 题配额，random.sample 抛 ValueError。
    sample60 的 N=60 不会溢出，这是「同一规则、不同 N」暴露出的规则缺陷，
    不是复制错误。已上报 Lead 裁定处理方式。

    cap_to_avail=True 时的处理（**改动，必须显式标注**）：
      1. 原规则算出配额；
      2. 超出可用题数的 repo 截到可用数（pallets: 4 -> 3）；
      3. 缺口按「剩余容量」顺延给还有余量的 repo（每轮各 +1，按容量降序、
         容量相同按 repo 名升序，保证确定性）。
    这样总数仍精确等于 N_TARGET，且不改变「保底 + 比例」的骨架。
    cap_to_avail=False 则完全照抄 sample60，N=100 时会抛错（保留以便复核）。
    """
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

    # 截到可用数，并记录溢出
    capped = {}
    for r in repos:
        if alloc[r] > len(by_repo[r]):
            capped[r] = len(by_repo[r])
        else:
            capped[r] = alloc[r]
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
    if deficit > 0:
        raise ValueError("题池总量不足以抽 %d 题（还差 %d）"
                         % (n_target, deficit))
    return capped


def sample100(gold):
    """确定性抽 100 题。与 sample60 同一 seed、同一规则、同一 RNG 用法。"""
    by_repo = collections.defaultdict(list)
    for iid in sorted(gold):
        by_repo[iid.split("__")[0]].append(iid)
    alloc = allocate(by_repo, N_TARGET)
    rng = random.Random(SEED)
    picked = []
    for r in sorted(by_repo):
        picked.extend(rng.sample(sorted(by_repo[r]), alloc[r]))
    return sorted(picked), alloc, {r: len(v) for r, v in by_repo.items()}


# ---------------------------------------------------------------- 统计
def auc(pos, neg):
    """Mann-Whitney 秩和 AUC，允许并列（并列取平均秩）。

    复制自 scripts/2026-11-09-m8-responsible-power.py 的 auc()，规则一致。
    """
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
    """Hanley-McNeil SE 与正态 95% CI。

    保留它只为与 S1f 的功效表对齐（那张表按独立样本算）。
    **它不是主 CI**——同一题内的函数不独立，这个 CI 会偏窄。
    """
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
    # 截到 [0, 1]：AUC 的定义域是 [0,1]，n_pos 很小时正态近似会越界
    # （dry-mock: 1 正例 17 负例 -> SE=0.305 -> [-0.098, 1.098]）。
    # 越界值本身是「样本太小」的信号，但不该作为 CI 写进产物。
    return se, (max(0.0, a - z * se), min(1.0, a + z * se))


def cluster_bootstrap_ci(rows, n_boot=BOOTSTRAP_N, seed=BOOTSTRAP_SEED,
                         score_key="verified_resp"):
    """按题聚类的 bootstrap CI（主 CI）。

    分析单位是 (题, 函数)，但同一题的 gold 函数不独立。故重采样的单位是**题**，
    不是函数：按 iid 有放回抽 n 道题，把这些题的全部函数拼起来重算 AUC。

    重采后若正例或负例为 0，该次跳过并计入 valid（有效次数）。
    """
    by_task = collections.defaultdict(list)
    for r in rows:
        by_task[r["iid"]].append(r)
    iids = sorted(by_task)
    if not iids:
        return None, 0, 0
    rng = random.Random(seed)
    vals = []
    n_skip = 0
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


# ---------------------------------------------------------------- dry-mock
def make_mock_caller(gold_targets):
    """自测用假 caller：**不调 API**，确定性作答。

    注意：它能看到 gold（仅 dry-mock），目的只是把整条聚合链路跑通、
    让 AUC 有值。真实运行时 caller 为 None，机制侧零 gold 可见。
    """
    import re
    def parse(tag_re, prompt):
        out = {}
        for k, v in re.findall(tag_re, prompt):
            out[k] = v
        return out

    def caller(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            syms = re.findall(r"\[(S\d+)\] (\S+)", prompt)
            start = syms[0][0] if syms else "S1"
            return ({"constraints": [
                {"cid": "C1", "trigger": "the reported behaviour",
                 "actual": "differs", "expected": "should behave correctly",
                 "anchors": ["main"], "source_span": "main"}],
                "start_symbol": start, "relation": "contain",
                "edit_hypothesis": "h"}, {})
        # 注意：fmap 的正则有 3 个捕获组（Fk, path, symbol），不能直接 dict()，
        # 必须显式映射成 {Fk: (path, symbol)}。
        fmap = {k: (p, s) for k, p, s in re.findall(
            r"\[(F\d+)\] path=(\S+) symbol=(\S+)", prompt)}
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        js = []
        for fk, _c in sorted(fmap.items()):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in cmap:
                js.append({"f": fk, "c": ck,
                           "verdict": "not_responsible",
                           "evidence": ev})
        return ({"judgments": js}, {})
    return caller


# ---------------------------------------------------------------- 单题
def run_one(iid, dry_mock=False, gold_targets=None):
    """跑一题（A2 臂）。返回 (record, rows)。rows 供聚合算 AUC。"""
    t0 = time.time()
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm("A2")()
        if dry_mock:
            m.caller = make_mock_caller(gold_targets)
        # 真模型：caller 保持 None，_call 内部走 llm.call_json
        pred = m.run_world(w, terms, text, budget=10)
        st = m.last_state
        rep = m.last_arm_report or {}
        led = w.ledger
    finally:
        w.close()

    rows = []
    funcs = []
    n_read = n_judged = 0
    for key, fs in st.funcs.items():
        if not (fs.read or fs.judged):
            continue
        n_read += 1
        if fs.judged:
            n_judged += 1
        claims = []
        for cl in getattr(fs, "claims", []):
            cid = cl.get("cid")
            v = cl.get("verdict")
            verified = cid in fs.verified.get(v, set())
            reason = None
            for d in (getattr(st, "downgraded", None) or []):
                if d.get("path") == fs.path and d.get("qname") == fs.qname \
                        and d.get("cid") == cid:
                    reason = d.get("reason")
                    break
            claims.append({"cid": cid, "verdict": v,
                           "verified": bool(verified),
                           "gate_reason": reason})
        claimed_resp = bool(fs.claimed.get("responsible"))
        verified_resp = bool(fs.verified.get("responsible"))
        is_gold = (fs.path, fs.qname) in (gold_targets or set())
        funcs.append({"path": fs.path, "qname": fs.qname,
                      "claims": claims,
                      "claimed_resp": claimed_resp,
                      "verified_resp": verified_resp})
        if fs.judged:
            rows.append({"iid": iid, "is_gold": is_gold,
                         "claimed_resp": 1.0 if claimed_resp else 0.0,
                         "verified_resp": 1.0 if verified_resp else 0.0})

    links = set()
    for key, fs in st.funcs.items():
        if fs.linked:
            links |= set(fs.linked)
    h1 = st.h1_metrics() if hasattr(st, "h1_metrics") else {}

    rec = {
        "iid": iid,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_s": round(time.time() - t0, 2),
        "plan_ok": bool(getattr(m, "last_plan_ok", True)),
        "judge_ok": bool(getattr(m, "last_judge_ok", True)),
        "n_constraints": len(getattr(st, "cons", {}) or {}),
        "n_anchor_rejected": int(getattr(m, "n_anchor_rejected", 0) or 0),
        "n_read": n_read,
        "n_judged": n_judged,
        "gen_calls": int(getattr(m, "gen_calls", 0)),
        "tokens": {"prompt": getattr(led, "gen_prompt_tokens", 0),
                   "output": getattr(led, "gen_output_tokens", 0)},
        "state_stats": {k: (list(v) if isinstance(v, set) else v)
                        for k, v in (rep.get("state_stats") or {}).items()},
        "cid_with_link": sorted(links),
        "h1": h1,
        "funcs": funcs,
        "status": "ok",
    }
    return rec, rows


# ---------------------------------------------------------------- 聚合
def aggregate(records, rows, gold, sample, outdir):
    """唯一接触 gold 的地方。算 AUC、CI、各项比率。"""
    pos = [r["verified_resp"] for r in rows if r["is_gold"]]
    neg = [r["verified_resp"] for r in rows if not r["is_gold"]]
    pos_c = [r["claimed_resp"] for r in rows if r["is_gold"]]
    neg_c = [r["claimed_resp"] for r in rows if not r["is_gold"]]

    a_v = auc(pos, neg)
    a_c = auc(pos_c, neg_c)
    se, ci_hm = hanley_mcneil_ci(pos, neg)
    ci_cl, n_valid, n_skip = cluster_bootstrap_ci(rows)

    # 可判分子集（§8.1）：cid_with_link 非空的题
    judgeable = {r["iid"] for r in records if r.get("cid_with_link")}
    rows_j = [r for r in rows if r["iid"] in judgeable]
    pos_j = [r["verified_resp"] for r in rows_j if r["is_gold"]]
    neg_j = [r["verified_resp"] for r in rows_j if not r["is_gold"]]
    a_j = auc(pos_j, neg_j)
    ci_hj = hanley_mcneil_ci(pos_j, neg_j)[1]
    ci_cj, n_valid_j, _ = cluster_bootstrap_ci(rows_j)

    h1s = [r.get("h1") or {} for r in records if r.get("status") == "ok"]
    def h1mean(k):
        vs = [h.get(k) for h in h1s if isinstance(h.get(k), (int, float))]
        return round(sum(vs) / len(vs), 4) if vs else None

    n_task = len(records)
    n_ok = sum(1 for r in records if r["status"] == "ok")
    n_resp_v = sum(1 for r in rows if r["verified_resp"])
    n_resp_c = sum(1 for r in rows if r["claimed_resp"])
    n_judged = sum(r.get("n_judged", 0) for r in records)

    summary = {
        "experiment": "S2-responsible-real",
        "arm": "A2",
        "n_tasks_requested": len(sample),
        "n_tasks_done": n_task,
        "n_tasks_ok": n_ok,
        "seed_sample": SEED,
        "seed_bootstrap": BOOTSTRAP_SEED,
        "bootstrap_n": BOOTSTRAP_N,
        "cand_mode": M8.CAND_MODE,
        "verdict_semantics": "v2_responsible",
        # ---- 主指标 ----
        "auc_verified_resp": round(a_v, 4) if a_v is not None else None,
        "auc_claimed_resp": round(a_c, 4) if a_c is not None else None,
        "auc_se_hanley_mcneil": round(se, 4) if se else None,
        "auc_ci_hm": [round(x, 4) for x in ci_hm] if ci_hm else None,
        "auc_ci_cluster": [round(x, 4) for x in ci_cl] if ci_cl else None,
        "bootstrap_valid_draws": n_valid,
        "bootstrap_skipped_draws": n_skip,
        "ci_primary": "auc_ci_cluster",
        # ---- 计数 ----
        "n_pos": len(pos),
        "n_neg": len(neg),
        "n_resp_verified_total": n_resp_v,
        "n_resp_claimed_total": n_resp_c,
        "responsible_rate_verified": (round(n_resp_v / n_judged, 4)
                                      if n_judged else None),
        "n_judged_total": n_judged,
        "n_read_total": sum(r.get("n_read", 0) for r in records),
        # ---- 失败率 ----
        "plan_fail_rate": (round(sum(1 for r in records
                                    if r["status"] == "fail:plan") / n_task, 4)
                           if n_task else None),
        "judge_fail_rate": (round(sum(1 for r in records
                                     if r["status"] == "fail:judge") / n_task, 4)
                            if n_task else None),
        "exc_rate": (round(sum(1 for r in records
                              if r["status"] == "fail:exc") / n_task, 4)
                     if n_task else None),
        # ---- H1 ----
        "h1_verbatim_rate": h1mean("verbatim_rate"),
        "h1_verbatim_and_relevant_rate": h1mean("verbatim_and_relevant_rate"),
        "h1_not_responsible_relevant_rate": h1mean(
            "not_responsible_relevant_rate"),
        "h1_shuffle_gap": h1mean("h1_shuffle_gap"),
        # ---- 可判分子集 ----
        "judgeable_n_tasks": len(judgeable),
        "judgeable_auc_verified_resp": (round(a_j, 4)
                                        if a_j is not None else None),
        "judgeable_ci_hm": ([round(x, 4) for x in ci_hj] if ci_hj else None),
        "judgeable_ci_cluster": ([round(x, 4) for x in ci_cj]
                                 if ci_cj else None),
        "judgeable_bootstrap_valid_draws": n_valid_j,
        "judgeable_n_pos": len(pos_j),
        "judgeable_n_neg": len(neg_j),
    }

    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "sample100.json").write_text(
        json.dumps({"seed": SEED, "n_target": N_TARGET,
                    "min_per_repo": MIN_PER_REPO,
                    "rule": "复制自 sample60，规则一致，仅 N_TARGET 不同",
                    "alloc": sample[1], "n_avail": sample[2],
                    "iids": sample[0]}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return summary


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=N_TARGET)
    ap.add_argument("--dry-mock", action="store_true",
                    help="用假 caller，不调 API（自测）")
    ap.add_argument("--resume", dest="resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    ts = time.strftime("%Y%m%dT%H%M%S")
    outdir = Path(args.outdir) if args.outdir else (
        ROOT / ("runs/009-mechanism-library/%s-S2-responsible" % ts))
    outdir.mkdir(parents=True, exist_ok=True)

    gold = E.load_gold(P0.lite_ids())
    picked, alloc, n_avail = sample100(gold)
    iids = picked[: args.n]

    print("=" * 78)
    print("S2 responsible 真模型判别力（%s）" % ("DRY-MOCK 不调 API"
                                                if args.dry_mock else "真模型"))
    print("  seed=%d  n_target=%d  min_per_repo=%d  本次跑 %d 题"
          % (SEED, N_TARGET, MIN_PER_REPO, len(iids)))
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
            if r.get("status", "").startswith("ok"):
                done[r["iid"]] = r
        print("  --resume：已完成 %d 题，跳过" % len(done))

    records, rows = [], []
    all_recs = []
    t_start = time.time()
    cum_tokens = 0
    n_new = 0

    for idx, iid in enumerate(iids, 1):
        if iid in done:
            rec = done[iid]
            records.append(rec)
            all_recs.append(rec)
            continue
        gold_set = {(t[0], t[1]) for t in (gold.get(iid) or {}).get("targets") or []
                    if isinstance(t, (list, tuple)) and len(t) >= 2}
        try:
            rec, rws = run_one(iid, dry_mock=args.dry_mock,
                               gold_targets=gold_set)
        except Exception as ex:
            rec = {"iid": iid, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "wall_s": 0, "status": "fail:exc",
                   "exc": "%s: %s" % (type(ex).__name__, ex),
                   "trace": traceback.format_exc()[-800:]}
            rws = []
            print("  [FAIL:exc] %s -> %s" % (iid, ex))
        if rec.get("status") == "ok" and not rec.get("plan_ok", True):
            rec["status"] = "fail:plan"
        elif rec.get("status") == "ok" and not rec.get("judge_ok", True):
            rec["status"] = "fail:judge"

        with tasks_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
        records.append(rec)
        all_recs.append(rec)
        rows.extend(rws)
        n_new += 1
        cum_tokens += sum((rec.get("tokens") or {}).values())

        if idx % 10 == 0 or idx == len(iids):
            el = time.time() - t_start
            print("  [%d/%d] 用时 %.0fs  token %d  状态 ok=%d fail=%d"
                  % (idx, len(iids), el, cum_tokens,
                     sum(1 for r in records if r["status"] == "ok"),
                     sum(1 for r in records if r["status"] != "ok")))

    # resume 时把已完成题的 rows 也补齐（重新从 funcs 还原）
    if done:
        rows = []
        for rec in records:
            for f in rec.get("funcs") or []:
                if not f.get("claims"):
                    continue
                is_gold = False
                key = (f.get("path"), f.get("qname"))
                gs = {(t[0], t[1])
                      for t in (gold.get(rec["iid"]) or {}).get("targets") or []
                      if isinstance(t, (list, tuple)) and len(t) >= 2}
                is_gold = key in gs
                rows.append({"iid": rec["iid"], "is_gold": is_gold,
                             "claimed_resp": 1.0 if f.get("claimed_resp") else 0.0,
                             "verified_resp": 1.0 if f.get("verified_resp") else 0.0})

    summary = aggregate(records, rows, gold, (picked, alloc, n_avail), outdir)

    print()
    print("%-34s %s" % ("AUC(verified responsible)", summary["auc_verified_resp"]))
    print("%-34s %s" % ("AUC(claimed responsible)", summary["auc_claimed_resp"]))
    print("%-34s %s" % ("CI (cluster bootstrap, 主)", summary["auc_ci_cluster"]))
    print("%-34s %s" % ("CI (Hanley-McNeil)", summary["auc_ci_hm"]))
    print("%-34s %s" % ("bootstrap 有效/跳过",
                        (summary["bootstrap_valid_draws"],
                         summary["bootstrap_skipped_draws"])))
    print("%-34s %s" % ("n_pos / n_neg", (summary["n_pos"], summary["n_neg"])))
    print("%-34s %s" % ("responsible 产出率",
                        summary["responsible_rate_verified"]))
    print("%-34s %s" % ("失败率 plan/judge/exc",
                        (summary["plan_fail_rate"], summary["judge_fail_rate"],
                         summary["exc_rate"])))
    print("%-34s %s" % ("可判分子集 AUC / n_pos",
                        (summary["judgeable_auc_verified_resp"],
                         summary["judgeable_n_pos"])))
    print()
    print("产物 %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())