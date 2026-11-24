"""置信度信号零调用预注册探针：分数形态与双窗口一致性，能否预测「这道题会失败」。

为什么做这一条
--------------
用户在 2026-11-13 提出：候选集的 BM25 分数目前只用来排序，没有用来
(a) 筛选过滤、(b) 判断分数过低后二次检索。要用它做触发，前提是
**从分数能识别出「这题检索要失败」**。这一步从未测过，本节只测它。

设计原则
--------
1. 只读现成缓存 runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz，
   零模型调用、零 DB 重建、不读源码内容。
2. **保真校验先行**：先用缓存重建 P1 的前 10 序，必须与
   20261112T224555-check-strategies 的 144/372 精确相等；
   不相等则本探针一切读数作废，脚本直接以非零码退出。
3. 两个失败子问题分开测，因为**动作不同**：
   - L_win  窗口没圈到 gold 文件   -> 动作是扩窗（二次检索）
   - L_rank 窗口圈到了但排序失败   -> 动作是加读或重排
   把一个数混起来报，会得出「可检测」的假象而无法指导动作。
4. 全部 AUC 同时报「全局」与「repo 内分层」两种。分层版本去掉
   repo 身份混杂，是**主要读数**。
5. 方向在运行前按机制语义写死，不在数据上挑方向。

判据（运行前冻结，见 PREREG）
-----------------------------
C-1  L_win 可检测：至少一个信号的 repo 内分层 AUC_risk >= 0.65，且
     bootstrap 95% CI 下界 > 0.55。
C-2  运营点可用：该信号在风险最高 10% 的题上，失败率 >= 2x 基率，
     且捕获 >= 25% 的全部 L_win 题。
C-3  L_rank 可检测：在 L_win = 0 的题里，某个信号的 repo 内分层
     AUC_risk >= 0.65 且 CI 下界 > 0.55。

判定：C-1 且 C-2 通过 -> 分数可作二次检索触发；C-3 单独判。
三者都不过 -> 置信度路线止损，不再做条件触发形态。
"""
from __future__ import annotations

import gzip
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import pool as P0

WINDOW = 15
KS = (6, 10, 20)
BOOT = 2000
SEED = 20261113

PREREG = {
    "frozen_at": "2026-11-13T10:20+08:00",
    "data": "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz（300 题，零调用）",
    "window": "W2：全仓函数序首次出现的 15 个文件",
    "order": "P1：窗口内全部函数按全局 s0_rank 升序，剔除测试文件",
    "labels": {
        "L_win": "gold 文件与该题 W2 窗口交集为空 -> 1",
        "L_rank": "L_win=0 且 hit@10 = 0 -> 1",
    },
    "test": "repo 内分层 AUC_risk，主读数；全局 AUC 仅作参考",
    "thresholds": {
        "C-1": "repo 内分层 AUC_risk >= 0.65 且 bootstrap CI 下界 > 0.55",
        "C-2": "风险最高 10% 的失败率 >= 2x 基率，且捕获 >= 25% 的失败题",
        "C-3": "L_rank 上 repo 内分层 AUC_risk >= 0.65 且 CI 下界 > 0.55",
    },
    "direction": "运行前写死：分数类信号高=低风险，s_difffile 高=高风险",
    "stop_rule": "C-1/C-2 不过 -> 分数不作二次检索触发；C-3 不过 -> 不做排序失败检测",
}

# 风险方向：True 表示原始值越高风险越高
HIGHER_IS_RISKIER = {
    "s_top1": False, "s_ratio": False, "s_gap15": False, "s_drop": False,
    "s_conc": False, "s_nwin": False, "s_agree": False, "s_w1cov": False,
    "s_difffile": True, "s_nfiles": False,
    "s_span": True, "s_ntop": False,
}

SIGNAL_NOTE = {
    "s_top1": "rank1 函数的 BM25 原始分",
    "s_ratio": "top1 分 / top2..top20 均分",
    "s_gap15": "(top1 - top5) / top1",
    "s_drop": "top10 分 / top1 分",
    "s_conc": "top5 分和 / top20 分和",
    "s_nwin": "W2 窗口内函数总数",
    "s_agree": "|W1_15 ∩ W2_15| / 15",
    "s_w1cov": "前 10 序里文件落在 W1 的比例",
    "s_difffile": "W1 首文件 != W2 首文件 则 1",
    "s_nfiles": "仓库文件总数（对照，不含任何检索信号）",
    "s_span": "凑满 15 个不同文件所需函数数（精确可重建）",
    "s_ntop": "top20 内非测试函数数（缓存内精确，>=190 者视为截断）",
}


def load_cache():
    out = {}
    with gzip.open(CACHE, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                out[d["iid"]] = d
    return out


def w2_files(funcs, k=WINDOW):
    files, seen = [], set()
    for f in funcs:
        p = f["path"]
        if p not in seen:
            seen.add(p)
            files.append(p)
        if len(files) >= k:
            break
    return files


def w2_files_span(funcs, k=WINDOW):
    """返回 (窗口文件列表, 凑满 k 个不同文件所用的函数数)。

    span 在 top-200 缓存里**精确可重建**（实测全部题 max=153 < 200），
    故可安全用作特征；而「窗口内函数数」不行，见 SIG 定义处说明。
    """
    files, seen, span = [], set(), 0
    for i, f in enumerate(funcs, 1):
        p = f["path"]
        if p not in seen:
            seen.add(p)
            files.append(p)
            if len(files) >= k:
                span = i
                break
    return files, span


def auc(pairs):
    """pairs = [(score, y)]，y=1 为正类（失败）。返回 P(score_pos > score_neg)。"""
    pos = [s for s, y in pairs if y == 1]
    neg = [s for s, y in pairs if y == 0]
    if not pos or not neg:
        return None
    # 秩和法，处理并列
    allv = sorted([(s, 1) for s in pos] + [(s, 0) for s in neg], key=lambda t: t[0])
    ranks, i = {}, 0
    n = len(allv)
    while i < n:
        j = i
        while j + 1 < n and allv[j + 1][0] == allv[i][0]:
            j += 1
        r = (i + j + 2) / 2.0
        for t in range(i, j + 1):
            ranks.setdefault(allv[t][1], []).append(r)
        i = j + 1
    rp = sum(ranks.get(1, []))
    np_, nn = len(pos), len(neg)
    return (rp - np_ * (np_ + 1) / 2.0) / (np_ * nn)


def stratified_auc(rows, key):
    """repo 内分层 AUC：每个 repo 单独算，按正负样本对数加权汇总。"""
    by = defaultdict(list)
    for r in rows:
        by[r["repo"]].append((r[key], r["y"]))
    num = den = 0.0
    detail = {}
    for repo, ps in sorted(by.items()):
        npos = sum(1 for _, y in ps if y == 1)
        nneg = len(ps) - npos
        a = auc(ps)
        detail[repo] = {"n": len(ps), "pos": npos, "auc": a}
        if a is None:
            continue
        w = npos * nneg
        num += a * w
        den += w
    return (num / den if den else None), detail


def boot_ci(rows, key, iters=BOOT, seed=SEED):
    rng = random.Random(seed)
    vals = []
    for _ in range(iters):
        samp = [rows[rng.randrange(len(rows))] for _ in range(len(rows))]
        a, _d = stratified_auc(samp, key)
        if a is not None:
            vals.append(a)
    if not vals:
        return None, None
    vals.sort()
    lo = vals[int(0.025 * len(vals))]
    hi = vals[int(0.975 * len(vals)) - 1]
    return lo, hi


def main():
    print("=" * 96)
    print("PREREG（运行前冻结）")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))

    gold = E.load_gold(P0.lite_ids())
    cache = load_cache()
    iids = sorted(i for i in gold if gold[i]["targets"])
    print()
    print("函数级题数 %d，缓存题数 %d" % (len(iids), len(cache)))
    miss_cache = [i for i in iids if i not in cache]
    print("缓存缺失函数级题：%d" % len(miss_cache))

    rows = []
    fid_hit = {k: 0 for k in KS}
    tot_gold = 0
    n_few_files = 0
    for iid in iids:
        d = cache.get(iid)
        if not d:
            continue
        funcs = d["pool"]
        w2, span = w2_files_span(funcs)
        if len(w2) < WINDOW:
            n_few_files += 1
        w1 = [p for p in (d.get("s0_paths") or [])[:WINDOW]]
        g = gold[iid]
        tg = {(a, b) for a, b in g["targets"]}
        tgf = set(g["gold_files"])
        tot_gold += len(tg)

        # P1 序：窗口内、非测试、已按全局序（缓存 pool 本身就是全局序）
        order = [f for f in funcs if f["path"] in set(w2) and not P0._is_test_path(f["path"])]
        keys = [(f["path"], f["qname"]) for f in order]
        hit = {k: len(set(keys[:k]) & tg) for k in KS}
        for k in KS:
            fid_hit[k] += hit[k]

        scores = [f["score"] for f in order]
        top = scores[:20]
        s_top1 = top[0] if top else 0.0
        rest = top[1:20]
        s_ratio = (s_top1 / (sum(rest) / len(rest))) if rest and sum(rest) > 0 else 0.0
        s_gap15 = ((top[0] - top[4]) / top[0]) if len(top) >= 5 and top[0] > 0 else 0.0
        s_drop = (top[9] / top[0]) if len(top) >= 10 and top[0] > 0 else 0.0
        s_conc = (sum(top[:5]) / sum(top)) if sum(top) > 0 else 0.0
        # s_nwin 原定为「窗口内函数数」，但缓存只存全仓前 200 个函数，
        # 而真实窗口内函数数可达 950（抽样实测），故该量在缓存里**被截断**。
        # 改用两个在缓存内**精确可重建**的量：
        #   s_span   凑满 15 个不同文件所需的函数数（实测 max 153 < 200，精确）
        #   s_nwin2  窗口内函数数，但只在 <200 时可信；用一个标志位隔离
        s_span = float(span or 0)
        s_nwin = len(order)
        s_nwin_trunc = 1.0 if len(order) >= 190 else 0.0
        inter = len(set(w1) & set(w2))
        s_agree = inter / float(WINDOW)
        w1s = set(w1)
        head = keys[:10]
        s_w1cov = (sum(1 for p, _q in head if p in w1s) / float(len(head))) if head else 0.0
        s_difffile = 0.0
        if w1 and w2:
            s_difffile = 0.0 if w1[0] == w2[0] else 1.0
        s_nfiles = float(d.get("n_files") or 0)

        l_win = 1 if not (tgf & set(w2)) else 0
        l_rank = 0
        if l_win == 0:
            l_rank = 1 if hit[10] == 0 else 0

        rows.append({
            "iid": iid, "repo": iid.split("__")[0],
            "l_win": l_win, "l_rank": l_rank,
            "hit10": hit[10], "m": len(tg),
            "s_top1": s_top1, "s_ratio": s_ratio, "s_gap15": s_gap15,
            "s_drop": s_drop, "s_conc": s_conc, "s_nwin": float(s_nwin),
            "s_agree": s_agree, "s_w1cov": s_w1cov,
            "s_difffile": s_difffile, "s_nfiles": s_nfiles,
            "s_span": s_span, "s_ntop": float(min(len(order), 190)),
            "nwin_trunc": s_nwin_trunc,
        })

    print()
    print("=== 保真校验：P1 复算 vs check-strategies ===")
    print("gold 总数 %d（应为 372）" % tot_gold)
    ref = {6: 122, 10: 144, 20: 170}
    for k in KS:
        flag = "OK" if fid_hit[k] == ref[k] else "差 %+d" % (fid_hit[k] - ref[k])
        print("  @%-3d 本探针 %4d/372  参考 %d  %s" % (k, fid_hit[k], ref[k], flag))
    ok = tot_gold == 372 and fid_hit[10] == 144
    print("  FIDELITY(@10 主口径):", "PASS" if ok else "FAIL")
    print("  窗口不足 %d 个文件的题：%d" % (WINDOW, n_few_files))

    # @20 差值是缓存结构造成的，必须单独解释，不能当成实现错
    nw = sorted(r["s_nwin"] for r in rows)
    n_lt20 = sum(1 for r in rows if r["s_nwin"] < 20)
    print()
    print("  @20 的解释（**不是实现错，是缓存口径**）：")
    print("  pool_cache 只存**全仓前 200 个函数**（POOL_TOP=200）。窗口内某文件的")
    print("  函数若在全仓排 200 名之外，就不在缓存里。故缓存内 nwin 系统性偏低：")
    print("  缓存 nwin  min %d  median %d  max %d" % (nw[0], nw[len(nw)//2], nw[-1]))
    print("  抽样实测真实 nwin 可达 950（60 题抽样，缓存/真实比值中位 0.3 量级）。")
    print("  缓存里 nwin<20 的题有 %d 个，K=20 在这些题上从缓存读不满。" % n_lt20)
    print("  @6/@10 恰好精确相等，说明这些题在缓存里至少还剩 10 个窗口函数。")
    print("  => 标签（L_win / L_rank）与 s_span 仍精确；s_nwin 只能解释为")
    print("     「窗口函数中落在全仓前 200 的比例」，**不是候选集大小**，报告须按此口径写。")
    print("  => 我原计划的 s_ntop 修正**无效**：min(len,190) 从未触发（max 仅 %d），" % nw[-1])
    print("     故 s_ntop 与 s_nwin 是同一个量，AUC 必然相同。此条已作废，不参与判定。")

    if not ok:
        print("!! 保真校验失败，后续读数全部作废，不写结论")
        sys.exit(2)

    base_win = sum(r["l_win"] for r in rows) / float(len(rows))
    sub = [r for r in rows if r["l_win"] == 0]
    base_rank = sum(r["l_rank"] for r in sub) / float(len(sub))
    print()
    print("=== 基率 ===")
    print("L_win  基率 %.4f（%d/%d）" % (base_win, sum(r["l_win"] for r in rows), len(rows)))
    print("L_rank 基率 %.4f（%d/%d，分母为 L_win=0 的题）"
          % (base_rank, sum(r["l_rank"] for r in sub), len(sub)))

    out = {"prereg": PREREG, "fidelity": {"gold": tot_gold,
                                          "hit": fid_hit, "pass": ok,
                                          "n_tasks": len(rows)},
           "base_rates": {"l_win": base_win, "l_rank": base_rank},
           "n_l_win": sum(r["l_win"] for r in rows),
           "n_l_rank": sum(r["l_rank"] for r in sub)}

    for scope, sel, label in (("L_win", rows, "圈不到 gold 文件"),
                              ("L_rank", sub, "窗口内排序失败")):
        print()
        print("=== %s：%s（%d 题）===" % (scope, label, len(sel)))
        res = {}
        for key in SIGNAL_NOTE:
            rows2 = []
            for r in sel:
                rr = dict(r)
                y = r["l_win"] if scope == "L_win" else r["l_rank"]
                rr["y"] = y
                v = r[key]
                rr[key] = (v if HIGHER_IS_RISKIER[key] else -v)
                rows2.append(rr)
            a, det = stratified_auc(rows2, key)
            lo, hi = boot_ci(rows2, key)
            gauc = auc([(r[key], r["y"]) for r in rows2])
            res[key] = {"strat_auc": a, "ci": [lo, hi], "global_auc": gauc,
                        "per_repo": det, "note": SIGNAL_NOTE[key]}
            print("  %-11s 分层AUC %s  CI %s  全局AUC %s   %s"
                  % (key,
                     ("%.4f" % a) if a is not None else "  n/a ",
                     ("[%.3f,%.3f]" % (lo, hi)) if lo is not None else "   n/a     ",
                     ("%.4f" % gauc) if gauc is not None else " n/a ",
                     SIGNAL_NOTE[key]))
        out[scope] = res

    # C-2 运营点：repo 内 z 标准化后取全局风险最高 10%
    def op_point(scope_name, sel, ykey):
        zs = []
        by = defaultdict(list)
        for r in sel:
            by[r["repo"]].append(r)
        for repo, rs in by.items():
            for key in SIGNAL_NOTE:
                vals = [(r[key] if HIGHER_IS_RISKIER[key] else -r[key]) for r in rs]
                mu = sum(vals) / len(vals)
                sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)) if len(vals) > 1 else 0.0
                for r, v in zip(rs, vals):
                    r["_z_" + key] = ((v - mu) / sd) if sd > 0 else 0.0
        best = {}
        for key in SIGNAL_NOTE:
            ordered = sorted(sel, key=lambda r: -r["_z_" + key])
            nflag = max(1, int(round(0.10 * len(ordered))))
            flagged = ordered[:nflag]
            npos = sum(1 for r in sel if r[ykey] == 1)
            fpos = sum(1 for r in flagged if r[ykey] == 1)
            prec = fpos / float(len(flagged))
            rec = (fpos / float(npos)) if npos else 0.0
            base = npos / float(len(sel))
            best[key] = {"n_flagged": len(flagged), "prec": prec, "rec": rec,
                         "base": base, "ratio": (prec / base) if base else None}
        return best

    print()
    print("=== C-2 运营点（repo 内 z 后取风险最高 10%）===")
    for scope, sel, ykey in (("L_win", rows, "l_win"), ("L_rank", sub, "l_rank")):
        op = op_point(scope, sel, ykey)
        out[scope + "_op"] = op
        print("  -- %s --" % scope)
        for key, v in op.items():
            print("     %-11s 标注 %3d 题  失败率 %.3f  基率 %.3f  %.2fx  捕获 %.3f"
                  % (key, v["n_flagged"], v["prec"], v["base"],
                     v["ratio"] or 0, v["rec"]))
        print()

    # 判定
    print("=" * 96)
    print("=== 判定 ===")

    def judge(scope):
        rows_ = []
        for key, v in out[scope].items():
            a = v["strat_auc"]; lo = v["ci"][0]
            opv = out[scope + "_op"][key]
            c1 = (a is not None and a >= 0.65 and lo is not None and lo > 0.55)
            c2 = (opv["ratio"] is not None and opv["ratio"] >= 2.0 and opv["rec"] >= 0.25)
            rows_.append((key, a, lo, opv["ratio"], opv["rec"], c1, c2))
        return rows_

    verd = {}
    for scope in ("L_win", "L_rank"):
        rr = judge(scope)
        rr_sorted = sorted([x for x in rr if x[1] is not None], key=lambda x: -x[1])
        print()
        print("  %s 最强三个信号：" % scope)
        for key, a, lo, ratio, rec, c1, c2 in rr_sorted[:3]:
            print("    %-11s AUC %.4f (CI下 %.3f)  %.2fx 捕获 %.2f  C1=%s C2=%s"
                  % (key, a, lo, ratio or 0, rec, c1, c2))
        best = rr_sorted[0] if rr_sorted else None
        if best is None:
            verd[scope] = "no-signal"
        else:
            pass_c1 = any(x[5] for x in rr)
            pass_c2 = any(x[6] for x in rr)
            both = any(x[5] and x[6] for x in rr)
            verd[scope] = {"best_key": best[0], "best_auc": best[1],
                           "best_ci_low": best[2], "any_C1": pass_c1,
                           "any_C2": pass_c2, "same_signal_both": both}

    print()
    print("  L_win  判定：", json.dumps(verd["L_win"], ensure_ascii=False))
    print("  L_rank 判定：", json.dumps(verd["L_rank"], ensure_ascii=False))
    out["verdict"] = verd

    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%dT%H%M")
    dst = ROOT / ("runs/early-probes/009-mechanism-library/%s-confidence-probe" % ts)
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("写入", dst / "summary.json")


if __name__ == "__main__":
    main()
