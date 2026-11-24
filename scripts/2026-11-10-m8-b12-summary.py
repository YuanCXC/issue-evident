"""S2a_3 三臂结果汇总：从 tasks.jsonl 算 G-B2-1 ... G-B2-6。

协议 4.14.8 的判据顺序写死，本脚本按同一顺序输出。

用法：python scripts/2026-11-10-m8-b12-summary.py --run <dir>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

import importlib.util
spec = importlib.util.spec_from_file_location(
    "b12", ROOT / "scripts/2026-11-10-m8-b12-driver.py")
b12 = importlib.util.module_from_spec(spec)
sys.modules["b12"] = b12
spec.loader.exec_module(b12)


def load(d):
    p = Path(d) / "tasks.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _firstread_readkeys(path):
    """从首轮记录取 read_keys，供缺字段的旧记录回退。

    为什么需要：三臂目录是**续跑拼接**的，最早那批记录写于
    `n_read_srcfile` / `read_keys` 落盘之前。若只在本目录里找，
    会有一半题「缺首读来源字段」而被分层跳过——那是**字段缺失**，
    不是「该题没有源文件读取」。
    """
    p = Path(path) / "tasks.jsonl"
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        out[r["iid"]] = [list(k) for k in (r.get("read_keys") or [])]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--firstread",
                    default="runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300",
                    help="首轮记录目录，用于回退读取 read_keys")
    a = ap.parse_args()
    fr_rk = _firstread_readkeys(a.firstread)
    rows = load(a.run)
    arms = sorted({r["arm"] for r in rows})
    print("run:", a.run)
    print("rows:", len(rows), " arms:", arms)
    ok = [r for r in rows if r.get("status") == "ok"]
    by_arm_n = {x: sum(1 for r in ok if r["arm"] == x) for x in arms}
    print("ok:", len(ok), " by arm:", by_arm_n)
    print()
    summ = {"run": str(a.run), "n_rows": len(rows), "n_ok": len(ok),
            "n_ok_by_arm": by_arm_n}

    print("== 各臂绝对读数 ==")
    per_arm = {}
    for arm in arms:
        rs = [r for r in ok if r["arm"] == arm]
        tot = sum(r["n_pool_gold"] for r in rs)
        hit = sum(r["n_hit"] for r in rs)
        nz = [r for r in rs if r["n_pool_gold"] > 0]
        per_arm[arm] = {"n": len(rs), "n_with_pool_gold": len(nz),
                        "pool_gold": tot, "hit": hit,
                        "rate": round(hit / max(1, tot), 4)}
        print("  %-3s n=%3d you-pertai=%3d chi-nei-gold=%4d hit=%3d %.1f%%"
              % (arm, len(rs), len(nz), tot, hit, 100 * hit / max(1, tot)))
    summ["per_arm"] = per_arm
    print()

    print("== G-B2-5 divergence (check first) ==")
    if "B1" in arms and "B2" in arms:
        dv = b12.divergence(rows, "B1", "B2")
        summ["G_B2_5_divergence"] = dv
        print("  compared %d, divergent %d (%.1f%%)"
              % (dv["n_compared"], dv["n_divergent"], 100 * dv["divergence_rate"]))
        print("  threshold >= 30 -> %s"
              % ("PASS" if dv["n_divergent"] >= 30 else "FAIL(no-information)"))
    else:
        print("  (missing B1 or B2)")
    print()

    # **口径已按 2026-11-10 用户裁定变更**：行区间指标整体废弃，
    # 只保留文件层与函数层。G-B2-3 从「evidence_span 行区间校验通过率」
    # 改为「源码事实（函数层）有效率」：一条 fact 若其 statement 里的非 issue
    # 标识符真的出现在所指函数的**函数体**中，即算有效。分子分母都是 fact 条数。
    # **这个数不能与旧的行区间通过率直接相减**（核验基准从「若干行」放宽到
    # 「整个函数体」，同一批输出在新口径下必然更高）。
    print("== G-B2-3 fact 有效率（函数层） / G-B2-4 fallback ==")
    b2 = [r for r in ok if r["arm"] == "B2"]
    if b2:
        n_fact = sum(r.get("n_facts") or 0 for r in b2)
        n_okf = sum(r.get("span_pass") or 0 for r in b2)
        n_fb = sum(1 for r in b2 if r.get("fallback"))
        fact_rate = n_okf / max(1, n_fact)
        fb_rate = n_fb / max(1, len(b2))
        n_pick = sum(len(r.get("picks") or []) for r in b2)
        n_link = sum(r.get("picks_with_verified_fact") or 0 for r in b2)
        summ["G_B2_3_fact"] = {"facts": n_fact, "facts_ok": n_okf,
                               "rate": round(fact_rate, 4),
                               "caliber": "statement_symbol_in_function_body"}
        summ["G_B2_4_fallback"] = {"n_tasks": len(b2), "n_fallback": n_fb,
                                   "rate": round(fb_rate, 4)}
        summ["feedback_linkage"] = {"picks": n_pick,
                                    "picks_with_verified_fact": n_link,
                                    "rate": round(n_link / max(1, n_pick), 4)}
        print("  fact 有效 %d/%d = %.1f%%  PASS>=80%% -> %s"
              % (n_okf, n_fact, 100 * fact_rate,
                 "PASS" if fact_rate >= 0.80 else "FAIL"))
        print("  fallback %d/%d = %.1f%%  PASS<=20%% -> %s"
              % (n_fb, len(b2), 100 * fb_rate,
                 "PASS" if fb_rate <= 0.20 else "FAIL"))
        print("  **反馈承接率** pick 挂在已核验 fact 上 %d/%d = %.1f%%"
              % (n_link, n_pick, 100 * n_link / max(1, n_pick)))
        # **必须分层报**：首批读集合若全是测试文件，模型提不出可核验的源文件事实。
        # 这不是 B2 的机制问题，是首轮读集合质量问题；两者混算会把 S2a 的
        # 结论算到 B2 头上。
        def _is_src(p):
            return not (p.startswith("tests/") or "/test_" in p
                        or p.endswith("test.py") or "/tests/" in p)
        layers = {"srcfile_read": [0, 0], "only_testfile_read": [0, 0]}
        for r in b2:
            # 优先用落盘的 n_read_srcfile；旧记录没有该字段时回退到 read_keys。
            # 两者都缺则**显式报未知**，不得默认归入任何一层——
            # 默认归类会产生「某层 0/0」这种看着像结论的假读数。
            if "n_read_srcfile" in r:
                n_src = r["n_read_srcfile"]
            else:
                rk_l = r.get("read_keys") or fr_rk.get(r["iid"])
                n_src = (sum(1 for k in rk_l if _is_src(k[0]))
                         if rk_l is not None else None)
            if n_src is None:
                print("     [警告] %s 缺首读来源字段，分层跳过该题" % r["iid"])
                continue
            lay = "srcfile_read" if n_src > 0 else "only_testfile_read"
            layers[lay][0] += r.get("span_pass") or 0
            layers[lay][1] += r.get("n_facts") or 0
        summ["G_B2_3_by_layer"] = {}
        for lay, (o, t) in layers.items():
            summ["G_B2_3_by_layer"][lay] = {"ok": o, "facts": t,
                                            "rate": round(o / max(1, t), 4)}
            print("     [分层] %-20s fact 有效 %d/%d = %.1f%%"
                  % (lay, o, t, 100 * o / max(1, t)))
        print("     **两层不可混算**：only_testfile_read 的失败源于首轮读集合，"
              "不是 B2 机制问题")
        # 更严格的一层：**fact 指向的函数本身**是源文件还是测试文件。
        # 「形式有效但指向测试函数」的 fact 能过核验，却对定位源缺陷无用，
        # 若并入分子会高估 B2 的实际贡献。
        cat = {"ok_src": 0, "ok_test": 0, "bad_src": 0, "bad_test": 0}
        for r in b2:
            for f in (r.get("facts") or []):
                s = _is_src(f.get("path") or "")
                k = ("ok_" if f.get("span_ok") else "bad_") + ("src" if s else "test")
                cat[k] += 1
        n_tot = sum(cat.values())
        summ["fact_category"] = dict(cat)
        summ["usable_source_facts"] = {
            "n": cat["ok_src"], "of": n_tot,
            "rate": round(cat["ok_src"] / max(1, n_tot), 4)}
        print("     [严格] 可用源码事实（有效 且 指向源文件）%d/%d = %.1f%%"
              % (cat["ok_src"], n_tot, 100 * cat["ok_src"] / max(1, n_tot)))
        print("            其中 有效但指向测试文件 %d（能过核验，对定位源缺陷无用）"
              % cat["ok_test"])
        print("    （这一项没有预设门槛，但为 0 说明「反馈驱动」只是措辞，"
              "picks 与该批事实无证据链）")
        why = defaultdict(int)
        for r in b2:
            for f in (r.get("facts") or []):
                why[str(f.get("span_why"))] += 1
        summ["G_B2_3_reasons"] = dict(why)
        print("  reasons:", dict(sorted(why.items(), key=lambda x: -x[1])[:6]))
    print()

    def show(tag, c, key):
        """两种口径分别打印，**不合成单一数字**（§8.0 可比性纪律）。"""
        f, g = c["caliber_function"], c["caliber_file"]
        print("== %s ==" % tag)
        print("  [函数层] %s %d/%d = %.1f%%  ->  %s %d/%d = %.1f%%   差 %+.2f pp"
              % (c_armA, f["%s_hit" % c_armA], f["den_total"],
                 100 * f["%s_rate" % c_armA],
                 c_armB, f["%s_hit" % c_armB], f["den_total"],
                 100 * f["%s_rate" % c_armB], f["delta_pp"]))
        print("           CI95 [%+.2f, %+.2f]  McNemar p=%.4g  (n_pairs=%d)"
              % (f["ci95"][0], f["ci95"][1], f["mcnemar_p"], c["n_pairs"]))
        print("  [文件层] %s %d/%d = %.1f%%  ->  %s %d/%d = %.1f%%   差 %+.2f pp"
              % (c_armA, g["%s_hit" % c_armA], g["den_total"],
                 100 * g["%s_rate" % c_armA],
                 c_armB, g["%s_hit" % c_armB], g["den_total"],
                 100 * g["%s_rate" % c_armB], g["delta_pp"]))
        print("           CI95 [%+.2f, %+.2f]  McNemar p=%.4g"
              % (g["ci95"][0], g["ci95"][1], g["mcnemar_p"]))
        print()

    if "B2" in arms and "B1" in arms:
        c_armA, c_armB = "B1", "B2"
        c1 = b12.paired_compare(rows, "B1", "B2")
        summ["G_B2_1"] = c1
        show("G-B2-1  B2 - B1", c1, "G_B2_1")
    if "B2" in arms and "B0" in arms:
        c_armA, c_armB = "B0", "B2"
        c2 = b12.paired_compare(rows, "B0", "B2")
        summ["G_B2_2"] = c2
        show("G-B2-2  B2 - B0'", c2, "G_B2_2")
    if "B1" in arms and "B0" in arms:
        print("== ref  B1 - B0 ==")
        c3 = b12.paired_compare(rows, "B0", "B1")
        summ["ref_B1_B0"] = c3
        print(json.dumps(c3, ensure_ascii=False, indent=1))
        print()
    tx = b12.paired_taxonomy(rows, "B2")
    summ["taxonomy"] = tx
    print("B2 wins:", tx["B2_wins"][:10])
    print("B1 wins:", tx["B1_wins"][:10])

    out = Path(a.run) / "summary.json"
    out.write_text(json.dumps(summ, ensure_ascii=False, indent=1), encoding="utf-8")
    print()
    print("->", out)


if __name__ == "__main__":
    main()