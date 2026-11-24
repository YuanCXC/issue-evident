"""字段角色探针：补 §4.32.5 明言「本轮未做，不得下此结论」的两个实验。

背景
----
§4.32.5 在 59 题上做了三面板角色审计（ALL/T1/GD），读数是
top1 字符串占比 47.7% vs gold 36.4%、gold 实现体占比 24.6% vs top1 18.9%。
但原文同时写明三条不能下结论的理由：
  ① 字符串在 Python 文件里本就占大量行（docstring/日志/错误信息）；
  ② 统计按出现次数加权，长文件天然更多；
  ③ 未做文件大小配对。
并要求「要证明它必须做同尺寸配对或逐词项反事实移除。本轮未做，不得下此结论。」

本脚本就做这两件。

============ 以下判据在运行前写死，跑完不得修改 ============

A 同尺寸配对（F-1）
------------------
做法：59 题里，把 top1 文件与 gold 文件按 token 数做配带匹配，
      比值 tok_gold / tok_top1 落在 [0.80, 1.25] 视为配对成功；
      只在配对成功的题上重算六类角色占比。

  F-1  PASS 条件：配对后 n >= 25，且 gold 实现体占比仍高于 top1 至少 3pp。
       否则 FAIL。

  为什么带子是 0.80-1.25：这是常见的 1:1 配带（上下各放宽 20-25%），
  运行前固定，不看结果挑。**不得因为配对数量不足而放宽带子**——
  放宽带子等于改判据，会让结论变成「我挑到了想要的样本」。

B 逐词项反事实移除（F-2）
-------------------------
做法：识别「字符串主导」的 issue 词项——该词在 top1 文件里的出现
      全落在字符串中的比例 >= 0.70。把这些词从查询里移除，
      用同一套文件级 BM25 重排，看 gold 文件是否进入前 15。
      同时跑控制臂：随机移除同样数量的词（固定种子）。

  F-2  PASS 条件：移除字符串主导词后 gold 文件 R@15 提升 >= +1.5pp，
       且 McNemar 精确二项双侧 p < 0.05；
       同时控制臂（随机移除等量词）的提升必须 < F-2 提升值的一半。
       任一不满足即 FAIL。

  控制臂的作用：如果随机删词也能提升这么多，那提升来自「少了一些
  噪声词」这个通用效应，不是「字符串词是噪声」这个具体机制。

============ 判据结束 ============

数据来源
--------
角色明细直接消费 runs/early-probes/009-mechanism-library/20261112T1825-resp-audit/deep.jsonl，
其中 terms[] 已含逐词项的 occ_top1 / occ_gold 与 roles_top1 / roles_gold
（六类：comment / string / import / signature / call / code）。
**不重做角色判定**——那部分已在 §4.32.5 做过，重做只会有实现漂移风险。

F-2 的检索必须真跑：移除词后要用 pool 的 BM25 重排文件。
分词复用 pool.tokenize_text，测试文件判定复用 pool._is_test_path。

用法
----
    python scripts/2026-11-12-m8-field-probe.py
    python scripts/2026-11-12-m8-field-probe.py --seeds 20"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import pool as P0mod

AUDIT_RUN = ROOT / "runs/early-probes/009-mechanism-library/20261112T1825-resp-audit"
OUT_DIR = ROOT / "runs/early-probes/2026-11-12-field-probe"

# ---- 判据常量：运行前写死，不得修改 ----
PAIR_LO, PAIR_HI = 0.80, 1.25
F1_MIN_N = 25
F1_MIN_GAP_PP = 3.0
STRING_DOMINANT_SHARE = 0.70
F2_MIN_GAIN_PP = 1.5
F2_MAX_P = 0.05
CONTROL_RATIO_CAP = 0.5
WINDOW = 15

ROLES = ("comment", "string", "import", "signature", "call", "code")


def exact_binom_two_sided(k, n, p=0.5):
    """精确二项检验（双侧），不引入 scipy。"""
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


# ============================================================ A 同尺寸配对
def role_shares(deep_rows):
    """按出现次数汇总六类角色占比（分子=该角色次数，分母=六类总次数）。"""
    out = {}
    for side in ("top1", "gold"):
        cnt = {r: 0 for r in ROLES}
        for d in deep_rows:
            for t in d.get("terms") or []:
                if t.get("panel") != "ALL":
                    continue
                rl = t.get("roles_" + side) or {}
                for r, v in rl.items():
                    if r in cnt:
                        cnt[r] += int(v or 0)
        tot = sum(cnt.values())
        out[side] = {r: (100.0 * cnt[r] / tot if tot else None) for r in ROLES}
        out[side + "_n_occ"] = tot
    return out


def run_f1(deep):
    """F-1：同尺寸配带匹配后重算角色占比。"""
    pairs, ratios_all = [], []
    for d in deep:
        t1, tg = d.get("tok_top1"), d.get("tok_gold")
        if not t1 or not tg:
            continue
        ratio = float(tg) / float(t1)
        ratios_all.append(ratio)
        if PAIR_LO <= ratio <= PAIR_HI:
            pairs.append(d)

    n = len(pairs)
    shares = role_shares(pairs) if n else None
    gap = None
    if shares:
        imp_gold = shares["gold"]["code"]
        imp_top1 = shares["top1"]["code"]
        gap = (imp_gold - imp_top1) if (imp_gold is not None
                                         and imp_top1 is not None) else None

    passed = bool(n >= F1_MIN_N and gap is not None and gap >= F1_MIN_GAP_PP)
    return {
        "criterion": "F-1: 配对后 n>=%d 且 gold 实现体占比高于 top1 至少 %.1fpp"
                     % (F1_MIN_N, F1_MIN_GAP_PP),
        "pair_band": [PAIR_LO, PAIR_HI],
        "n_total": len(deep),
        "n_paired": n,
        "pair_shortfall": (F1_MIN_N - n) if n < F1_MIN_N else 0,
        "role_shares_paired_pct": shares,
        "impl_gap_pp": round(gap, 2) if gap is not None else None,
        "PASS": passed,
        "verdict_note": ("" if passed else
                         "配对题数 %d 未达门槛 %d，F-1 无法判定为 PASS"
                         % (n, F1_MIN_N)),
    }, pairs, ratios_all


# ============================================================ B 反事实移除
def string_dominant_terms(row, share=STRING_DOMINANT_SHARE):
    """识别「字符串主导」的 issue 词项。

    判据（运行前写死）：该词在 top1 文件里的出现次数中，
    落在字符串里的比例 >= share（默认 0.70）。

    只统计 ALL 面板的词项（T1/GD 是选出来的子集，有选择偏置）。
    返回词项字符串列表。
    """
    out = []
    for t in row.get("terms") or []:
        if t.get("panel") != "ALL":
            continue
        occ = int(t.get("occ_top1") or 0)
        if occ <= 0:
            continue
        n_str = int((t.get("roles_top1") or {}).get("string") or 0)
        if n_str / occ >= share:
            out.append(str(t.get("term") or ""))
    return [x for x in out if x]


def file_bm25_topk(p0, q_terms, k=WINDOW):
    """文件级单路 BM25 重排，返回前 k 个文件。

    为什么必须单路：§4.32.5 的问题是「词项落在字符串里所以匹配到背景信息」。
    4 路 RRF 会混入路径/符号/PRF 三路，删词对它们的影响不同，
    混在一起就说不清提升来自哪一路。单路隔离才干净。

    BM25 与分词**全部复用 pool 的实现**，不自己写。
    """
    bm = P0mod.BM25(p0.counters, p0.lengths)
    scores = bm.score_query(q_terms)
    order = sorted(range(len(p0.paths)), key=lambda i: (-scores[i], i))
    return [p0.paths[i] for i in order[:k]]


def run_f2(deep, seeds=20):
    """F-2：移除字符串主导词 vs 随机移除等量词（控制臂）。

    控制臂跑 seeds 次随机，取其提升的**均值**与 F-2 比。
    随机种子固定，保证可复现。
    """
    rows = []
    t0 = time.time()
    for idx, d in enumerate(deep, 1):
        iid = d["iid"]
        gold = d.get("gold")
        if not gold:
            continue
        try:
            terms, _text = P0mod.issue_terms(iid)
        except Exception as exc:
            print("  [skip] %s: %s" % (iid, exc))
            continue
        w = None
        try:
            w = P0mod.Pool(iid)
            w.build(terms)
            p0 = w
            base_top = file_bm25_topk(p0, terms)
            base_hit = gold in base_top

            dom = string_dominant_terms(d)
            dom_set = set(dom)
            kept = [t for t in terms if t not in dom_set]
            if not dom or len(kept) == len(terms):
                # 没有可移除的词，该题对 F-2 无信息
                rows.append({"iid": iid, "gold": gold, "n_dom": len(dom),
                             "skipped": True, "base_hit": base_hit})
                continue
            rm_top = file_bm25_topk(p0, kept)
            rm_hit = gold in rm_top

            # 控制臂：随机移除同样数量的词
            ctrl_hits = []
            for s in range(seeds):
                rng = random.Random(hash((iid, s)) & 0x7FFFFFFF)
                pool_terms = [t for t in terms]
                rng.shuffle(pool_terms)
                drop = set(pool_terms[: len(dom)])
                ctrl_kept = [t for t in terms if t not in drop]
                if len(ctrl_kept) == len(terms):
                    ctrl_hits.append(base_hit)
                    continue
                ct = file_bm25_topk(p0, ctrl_kept)
                ctrl_hits.append(gold in ct)
            rows.append({
                "iid": iid, "gold": gold, "n_dom": len(dom), "skipped": False,
                "dom_terms": dom[:20],
                "base_hit": base_hit, "rm_hit": rm_hit,
                "ctrl_hit_mean": (sum(ctrl_hits) / len(ctrl_hits)
                                  if ctrl_hits else None),
            })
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
        if idx % 10 == 0:
            print("  [F2 %d/%d] Pool._cache=%d  %.1fs"
                  % (idx, len(deep), len(P0mod.Pool._cache), time.time() - t0))

    valid = [r for r in rows if not r.get("skipped")]
    n = len(valid)
    if not n:
        return {"criterion": "F-2", "n_valid": 0, "PASS": False,
                "verdict_note": "没有可移除字符串主导词的题，F-2 无法执行"}, rows

    base_rate = sum(1 for r in valid if r["base_hit"]) / n
    rm_rate = sum(1 for r in valid if r["rm_hit"]) / n
    ctrl_rate = sum(r["ctrl_hit_mean"] for r in valid) / n
    gain_pp = 100.0 * (rm_rate - base_rate)
    ctrl_gain_pp = 100.0 * (ctrl_rate - base_rate)

    b = sum(1 for r in valid if (not r["base_hit"]) and r["rm_hit"])
    c = sum(1 for r in valid if r["base_hit"] and (not r["rm_hit"]))
    p = exact_binom_two_sided(b, b + c) if (b + c) else None

    ctrl_ok = (ctrl_gain_pp < abs(gain_pp) * CONTROL_RATIO_CAP) if gain_pp else False
    passed = bool(gain_pp >= F2_MIN_GAIN_PP and p is not None
                  and p < F2_MAX_P and ctrl_ok)

    return {
        "criterion": ("F-2: 移除字符串主导词后 R@15 提升>=%.1fpp 且 McNemar p<%.2f；"
                      "控制臂提升须 < F-2 的一半")
                     % (F2_MIN_GAIN_PP, F2_MAX_P),
        "n_valid": n,
        "n_skipped_no_dom": len(rows) - n,
        "base_rate@15": round(base_rate, 4),
        "rm_rate@15": round(rm_rate, 4),
        "ctrl_rate@15_mean": round(ctrl_rate, 4),
        "gain_pp": round(gain_pp, 2),
        "ctrl_gain_pp": round(ctrl_gain_pp, 2),
        "ctrl_ratio_vs_gain": (round(ctrl_gain_pp / gain_pp, 3) if gain_pp else None),
        "mcnemar_b_only_rm": b,
        "mcnemar_c_only_base": c,
        "mcnemar_p_two_sided": round(p, 4) if p is not None else None,
        "control_arm_ok": bool(ctrl_ok),
        "seeds": seeds,
        "PASS": passed,
        "verdict_note": ("" if passed else
                         "提升 %.2fpp (需>=%.1f) / p=%s (需<%.2f) / 控制臂 %.2fpp (需<%.2f)"
                         % (gain_pp, F2_MIN_GAIN_PP,
                            round(p, 4) if p is not None else None, F2_MAX_P,
                            ctrl_gain_pp, abs(gain_pp) * CONTROL_RATIO_CAP)),
    }, rows


def print_report(f1, f2):
    print()
    print("=" * 92)
    print("A 同尺寸配对（F-1）")
    print("=" * 92)
    print("  判据: %s" % f1["criterion"])
    print("  配带: tok_gold / tok_top1 in [%.2f, %.2f]" % tuple(f1["pair_band"]))
    print("  总题数 %d -> 配对成功 %d 题（门槛 %d，缺口 %d）"
          % (f1["n_total"], f1["n_paired"], F1_MIN_N, f1["pair_shortfall"]))
    if f1["role_shares_paired_pct"]:
        s = f1["role_shares_paired_pct"]
        print("  配对后角色占比（%%）:")
        print("    %-10s %-8s %-8s %-8s %-8s %-8s %-8s"
              % ("侧", "注释", "字符串", "import", "签名", "调用", "实现体"))
        for side in ("top1", "gold"):
            v = s[side]
            print("    %-10s %-8.1f %-8.1f %-8.1f %-8.1f %-8.1f %-8.1f"
                  % (side, v["comment"], v["string"], v["import"],
                     v["signature"], v["call"], v["code"]))
        print("    实现体差（gold - top1）: %s pp" % f1["impl_gap_pp"])
    print("  >>> F-1 = %s" % ("PASS" if f1["PASS"] else "FAIL"))
    if f1["verdict_note"]:
        print("      理由: %s" % f1["verdict_note"])
    print()
    print("=" * 92)
    print("B 逐词项反事实移除（F-2）")
    print("=" * 92)
    print("  判据: %s" % f2["criterion"])
    if not f2.get("n_valid"):
        print("  >>> F-2 = FAIL（%s）" % f2.get("verdict_note", ""))
        return
    print("  有效题数 %d（跳过 %d，无可移除词）"
          % (f2["n_valid"], f2["n_skipped_no_dom"]))
    print("  基线 R@15           %.4f" % f2["base_rate@15"])
    print("  移除字符串主导词后   %.4f   (提升 %+.2f pp)"
          % (f2["rm_rate@15"], f2["gain_pp"]))
    print("  控制臂(随机等量)     %.4f   (提升 %+.2f pp, %d 次均值)"
          % (f2["ctrl_rate@15_mean"], f2["ctrl_gain_pp"], f2["seeds"]))
    print("  McNemar: 只反事实命中 %d / 只基线命中 %d / p = %s"
          % (f2["mcnemar_b_only_rm"], f2["mcnemar_c_only_base"],
             f2["mcnemar_p_two_sided"]))
    print("  控制臂是否达标（提升 < F-2 的一半）: %s"
          % ("是" if f2["control_arm_ok"] else "否"))
    print("  >>> F-2 = %s" % ("PASS" if f2["PASS"] else "FAIL"))
    if f2["verdict_note"]:
        print("      理由: %s" % f2["verdict_note"])
    print()
    print("=" * 92)
    print("方向 05（源码字段感知检索）立项判断依据")
    print("=" * 92)
    if f1["PASS"] and f2["PASS"]:
        print("  两项均 PASS：尺寸不是唯一解释，且移除字符串词能提升 R@15。")
        print("  方向 05 具备立项的因果证据。")
    elif f2["PASS"]:
        print("  F-2 PASS 但 F-1 FAIL：反事实证据成立，但配对样本不足以排除尺寸解释。")
    elif f1["PASS"]:
        print("  F-1 PASS 但 F-2 FAIL：角色差异存在，但移除字符串词不能改善排序。")
    else:
        print("  两项均 FAIL：现有数据不支持方向 05 立项。")
    print("  注意：本脚本只判定「是否有因果证据」，不判定方向 05 的收益大小。")
    print("=" * 92)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--outdir", default=str(OUT_DIR))
    args = ap.parse_args()

    deep_p = AUDIT_RUN / "deep.jsonl"
    if not deep_p.exists():
        raise SystemExit("缺少 %s" % deep_p)
    deep = [json.loads(l) for l in deep_p.open(encoding="utf-8")]
    print("读入 %d 题（%s）" % (len(deep), deep_p))

    print()
    print("跑 A 同尺寸配对（不调模型）...")
    f1, pairs, ratios = run_f1(deep)

    print()
    print("跑 B 逐词项反事实移除（不调模型）...")
    f2, rows = run_f2(deep, seeds=args.seeds)

    print_report(f1, f2)

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "criteria_locked_before_run": {
            "F1": {"pair_band": [PAIR_LO, PAIR_HI], "min_n": F1_MIN_N,
                   "min_gap_pp": F1_MIN_GAP_PP},
            "F2": {"string_dominant_share": STRING_DOMINANT_SHARE,
                   "min_gain_pp": F2_MIN_GAIN_PP, "max_p": F2_MAX_P,
                   "control_ratio_cap": CONTROL_RATIO_CAP},
        },
        "F1": f1,
        "F2": f2,
        "F1_paired_iids": [d["iid"] for d in pairs],
        "F1_ratio_distribution": {
            "min": round(min(ratios), 4) if ratios else None,
            "max": round(max(ratios), 4) if ratios else None,
            "median": (round(sorted(ratios)[len(ratios) // 2], 4)
                       if ratios else None),
        },
        "F2_per_task": rows,
    }
    (out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("已写:", out / "result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
