"""K=50 候选预算下的召回与「按质量分档决定是否二次检索」的零调用测量。

为什么做
--------
用户在 2026-11-13 指出两件事：
  1. 二次检索必须有条件，不能所有题都做，否则会稀释已有高质量排名；
  2. 候选预算按 50 个来算。

此前全部实验臂的 K 只有 6 / 10 / 20，K=50 从未测过。
另外 pool_cache.jsonl.gz 只存全仓前 200 个函数，实测窗口内函数数在缓存里
中位仅 40、63.3% 的题不满 50，故 K=50 **必须重建池**，不能用缓存。

本脚本零模型调用，只重建池并做纯排序计数。

两个问题分开答
--------------
Q1 绝对读数：F15 与 F30 两个窗口在 K=6/10/20/50 上的召回是多少？
Q2 条件化：把题按**基线 K=50 命中质量**分档，看 F15->F30 的增量
   在哪一档为正、哪一档为负，从而给出门控阈值。

为什么 Q2 用「基线质量」而不是 s_nwin 分档
------------------------------------------
上一轮实测 s_nwin 的 AUC 是 0.7244，但分五档后 R@10 是
45.59 / 45.71 / 55.84 / 20.25 / 28.21 —— **非单调，第 3 档最好**。
单标量 AUC 掩盖了这个形状，直接拿它做门控会误判。
故本脚本改用**基线自身命中**分档，这是后验的，只能用来定位
「条件该设在什么位置」，不能当作可部署门控；可部署门控必须先能
在检索阶段观测到，这一条本轮不解决，只测上界。

判据（运行前冻结）
-----------------
PR-1 绝对读数必须可分：F15 与 F30 的 K=50 召回都要报，
     并给出逐题配对 McNemar（判据 = 该题 K=50 覆盖全部 gold）。
PR-2 条件化有空间：存在一个基线质量分档 g，使
     Δ_g(F15->F30) > 0 且 Δ_{高档}(F15->F30) <= 0。
     若所有档的 Δ 都 <= 0，则「条件二次检索」在本数据上无空间。
PR-3 稀释可测量：报告并集臂（W1 ∪ W2 取 K=50）相对 F15 的
     Δ文件覆盖与 Δ命中之比，若比 < 0.35 则视为「加候选转化率低」。

止损：PR-1 只报读数；PR-2 不过 -> 不做条件二次检索；
      PR-3 比 < 0.35 -> 扩候选这条路的性价比不成立。
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))

import evaluate as E
import pool as P0
import p1_access as P1

KS = (6, 10, 20, 50)
W_F15 = 15
W_F30 = 30
CACHE_EVERY = 20

PREREG = {
    "frozen_at": "2026-11-13T11:50+08:00",
    "data": "data/原始数据/repository_runtime_benchmark.sqlite3（重建池，非缓存）",
    "tasks": "Lite 300 中有函数级 gold 的 294 题 / 372 gold",
    "windows": {"F15": 15, "F30": 30, "定义": "全仓函数序首次出现的 F 个不同文件"},
    "order": "窗口内全部函数按全局 s0_rank 升序，剔除测试文件（P1 口径）",
    "ks": list(KS),
    "gate": "按基线 F15 在 K=50 的命中率分 5 档（后验，仅定位阈值，非可部署门控）",
}


def w_files(allf, k):
    out, seen = [], set()
    for f in allf:
        p = f["path"]
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= k:
            break
    return out


def order_in(allf, fileset):
    out = [f for f in allf if f["path"] in fileset
           and not P0._is_test_path(f["path"])]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def hits_at(funcs, targets, k):
    head = {(f["path"], f["qname"]) for f in funcs[:k]}
    return len(head & targets)


def exact_binom_two_sided(k, n, p=0.5):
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


def mcnemar(pairs, key_a, key_b, gold_total_of):
    """任务级配对：判据 = 该题在 K 下是否覆盖全部 gold。"""
    b = c = 0
    for p in pairs:
        ta = gold_total_of(p)
        ha = p[key_a] == ta and ta > 0
        hb = p[key_b] == ta and ta > 0
        if ha and not hb:
            b += 1
        elif hb and not ha:
            c += 1
    n = b + c
    return {"a_only": b, "b_only": c, "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(b, n), 4) if n else None}


def main():
    print("=" * 96)
    print("PREREG（运行前冻结）")
    print(json.dumps(PREREG, ensure_ascii=False, indent=1))
    print()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(i for i in gold if gold[i]["targets"])
    print("函数级题数 %d" % len(iids))
    print("=" * 96)

    per = []
    t0 = time.time()
    for idx, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            allf = w.all_functions()
            f15 = w_files(allf, W_F15)
            f30 = w_files(allf, W_F30)
            s15, s30 = set(f15), set(f30)

            o15 = order_in(allf, s15)
            o30 = order_in(allf, s30)

            tg = {(a, b) for a, b in gold[iid]["targets"]}
            tgf = set(gold[iid]["gold_files"])

            rec = {"iid": iid, "repo": iid.split("__")[0], "m": len(tg),
                   "n_files": len(w._p0.paths),
                   "nwin15": len(o15), "nwin30": len(o30),
                   "file_cov15": int(bool(tgf & s15)),
                   "file_cov30": int(bool(tgf & s30))}
            for k in KS:
                rec["h15_%d" % k] = hits_at(o15, tg, k)
                rec["h30_%d" % k] = hits_at(o30, tg, k)
            per.append(rec)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print("  [error] %s: %s" % (iid, exc))
        finally:
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass
            del w
            import gc
            gc.collect()
        if idx % CACHE_EVERY == 0:
            print("  [%d/%d] %.0fs" % (idx, len(iids), time.time() - t0), flush=True)

    wall = round(time.time() - t0, 1)
    n = len(per)
    gt = sum(p["m"] for p in per)
    if n == 0 or gt == 0:
        print("!! 没有成功处理的题，全部作废，不写结论")
        sys.exit(3)
    print()
    print("完成 %d 题，gold %d，耗时 %.0fs" % (n, gt, wall))

    out = {"prereg": PREREG, "n_tasks": n, "gold_total": gt, "wall_s": wall}

    # ---------- Q1 绝对读数 ----------
    print()
    print("=== Q1 绝对读数（%d 题 / %d gold）===" % (n, gt))
    print("%-6s %12s %12s %10s %12s" % ("K", "F15 命中", "F30 命中", "差", "配对 p"))
    q1 = {}
    for k in KS:
        a = sum(p["h15_%d" % k] for p in per)
        b = sum(p["h30_%d" % k] for p in per)
        mc = mcnemar(per, "h15_%d" % k, "h30_%d" % k, lambda p: p["m"])
        q1[k] = {"f15": a, "f30": b, "diff": b - a,
                 "rate15": round(a / gt, 4), "rate30": round(b / gt, 4),
                 "mcnemar": mc}
        print("%-6d %8d (%.4f) %8d (%.4f) %+6d  %s"
              % (k, a, a / gt, b, b / gt, b - a,
                 ("p=%.4f  F15独有%d / F30独有%d"
                  % (mc["p_two_sided"], mc["a_only"], mc["b_only"]))
                 if mc["p_two_sided"] is not None else "n/a"))
    out["q1"] = q1

    fc15 = sum(p["file_cov15"] for p in per)
    fc30 = sum(p["file_cov30"] for p in per)
    nw15 = sorted(p["nwin15"] for p in per)
    nw30 = sorted(p["nwin30"] for p in per)
    print()
    print("文件覆盖: F15 %d/%d   F30 %d/%d   (+%d 题)" % (fc15, n, fc30, n, fc30 - fc15))
    print("窗口内非测试函数数（真实值，非缓存）:")
    print("  F15: 中位 %d  均值 %.1f  最小 %d  最大 %d"
          % (nw15[n // 2], sum(nw15) / n, nw15[0], nw15[-1]))
    print("  F30: 中位 %d  均值 %.1f  最小 %d  最大 %d"
          % (nw30[n // 2], sum(nw30) / n, nw30[0], nw30[-1]))
    print("  K=50 在 F15 下候选不足的题: %d" % sum(1 for x in nw15 if x < 50))
    out["file_cov"] = {"f15": fc15, "f30": fc30}
    out["nwin"] = {"f15_median": nw15[n // 2], "f15_mean": sum(nw15) / n,
                   "f30_median": nw30[n // 2], "f30_mean": sum(nw30) / n,
                   "f15_lt50": sum(1 for x in nw15 if x < 50)}

    # ---------- Q2 按基线质量分档 ----------
    print()
    print("=== Q2 按基线（F15, K=50）质量分档，看 F30 扩展的增量 ===")
    for p in per:
        p["base_rate"] = p["h15_50"] / float(p["m"]) if p["m"] else 0.0
    order = sorted(per, key=lambda p: -p["base_rate"])
    print("%-14s %5s %6s %9s %9s %8s %8s" % ("档(按基线R@50)", "题数", "gold",
                                             "F15命中", "F30命中", "Δ", "Δpp"))
    q2 = []
    tot15 = tot30 = totg = 0
    for i in range(5):
        seg = order[i * n // 5:(i + 1) * n // 5]
        g = sum(p["m"] for p in seg)
        a = sum(p["h15_50"] for p in seg)
        b = sum(p["h30_50"] for p in seg)
        tot15 += a
        tot30 += b
        totg += g
        lo = order[i * n // 5]["base_rate"]
        hi = seg[-1]["base_rate"]
        label = "第%d档[%.2f-%.2f]" % (i + 1, hi, lo)
        print("%-14s %5d %6d %9d %9d %+8d %+8.2f"
              % (label, len(seg), g, a, b, b - a, 100.0 * (b - a) / g))
        q2.append({"bin": i + 1, "n": len(seg), "gold": g,
                   "f15": a, "f30": b, "diff": b - a,
                   "diff_pp": round(100.0 * (b - a) / g, 2),
                   "rate_lo": round(hi, 4), "rate_hi": round(lo, 4)})
    print("%-14s %5d %6d %9d %9d %+8d %+8.2f"
          % ("合计", n, totg, tot15, tot30, tot30 - tot15,
             100.0 * (tot30 - tot15) / totg))
    out["q2"] = q2

    # PR-2 判定
    pos = [x for x in q2 if x["diff"] > 0]
    high = [x for x in q2 if x["bin"] <= 2]
    high_ok = all(x["diff"] <= 0 for x in high)
    pr2 = len(pos) > 0 and high_ok
    print()
    print("PR-2 判定: 有正增量档 %s ; 高档(1-2)全部<=0 %s  ->  %s"
          % ([x["bin"] for x in pos], high_ok, "PASS" if pr2 else "FAIL"))

    # 最佳门控：只在 delta>0 的档做二次检索
    if pos:
        sel = [p for p in order
               if any(order.index(p) < (i + 1) * n // 5 and order.index(p) >= i * n // 5
                      for i in [x["bin"] - 1 for x in pos])]
        gs = sum(p["m"] for p in sel)
        a = sum(p["h15_50"] for p in sel)
        b = sum(p["h30_50"] for p in sel)
        print("  若只在正增量档(%s)做二次检索：%d 题 %.0f%% / gold %d -> %d (%+d, %+.2fpp)"
              % ([x["bin"] for x in pos], len(sel), 100.0 * len(sel) / n, a, b, b - a,
                 100.0 * (b - a) / gs))
        out["gate_sim"] = {"bins": [x["bin"] for x in pos], "n": len(sel),
                           "gold": gs, "f15": a, "f30": b, "diff": b - a,
                           "diff_pp": round(100.0 * (b - a) / gs, 2)}

    out["pr2_pass"] = pr2
    print()
    print("PR-3 稀释比：见 Q1 文件覆盖增量 vs K=50 命中增量")
    dfc = fc30 - fc15
    dh = q1[50]["diff"]
    ratio = (dh / float(dfc)) if dfc else None
    print("  Δ文件覆盖 = %+d 题，Δ命中@50 = %+d 个，比 = %s"
          % (dfc, dh, ("%.3f" % ratio) if ratio is not None else "n/a"))
    out["pr3"] = {"d_file_cov": dfc, "d_hit50": dh, "ratio": ratio,
                  "pass": (ratio is not None and ratio >= 0.35)}

    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%dT%H%M")
    dst = ROOT / ("runs/early-probes/009-mechanism-library/%s-k50-gate" % ts)
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (dst / "per_task.json").write_text(
        json.dumps(per, ensure_ascii=False), encoding="utf-8")
    print()
    print("写入", dst)


if __name__ == "__main__":
    main()
