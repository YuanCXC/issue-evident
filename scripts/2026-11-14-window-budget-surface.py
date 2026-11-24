# -*- coding: utf-8 -*-
"""窗口 x 预算 召回曲面：一次建池，扫多个 file_window 与输出预算 K。

回答一个问题：把「预算」拉高能不能碰到外部最强基线的 ~0.89？
int2 离线扫描已证明：read.reads / output.top_k 拉到无穷，召回天花板
只有 0.7177（15 文件窗口内有 276/372 gold，窗口外 96 个碰不到）。
本脚本把 file_window 也作为旋钮，算清「扩窗口能把天花板抬到多少」。

零模型调用。一次 P1World 建池后，同一 allf 复用所有窗口值。
口径与权威 2x2 基线逐位一致：W2 窗口、global 序、剔测试、S1 gold。

AGENTS.md §7：每轮 w.close() / del / gc.collect()；memguard.watch()；
逐题落盘 rows.jsonl 可续跑；每 25 题打印 RSS 与 Pool._cache。
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import memguard
import pool as P0
import p1_access as P1

WINDOWS = (10, 15, 20, 30, 40, 50, 75, 100, 150, 200)
KS = (1, 3, 5, 6, 8, 10, 15, 20, 30, 50, 100, 200, 400)
LOGEVERY = 25
NL = chr(10)


def window_files(allf, n):
    files, seen = [], set()
    for f in allf:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= n:
            break
    return files


def order_global(allf, fset, drop_test=True):
    out = [f for f in allf
           if f["path"] in fset and not (drop_test and P0._is_test_path(f["path"]))]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def run(args):
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library" /
        (datetime.now().strftime("%Y%m%dT%H%M") + "-window-budget-surface"))
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"

    done = set()
    if args.resume and rows_path.exists():
        with rows_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["iid"])
                except Exception:
                    pass
        print("断点续跑：已完成 %d 题" % len(done))

    print("题数 %d  WINDOWS=%s  KS=%s" % (len(iids), list(WINDOWS), list(KS)))
    print("输出 %s" % outdir)
    print("=" * 88)

    t0 = time.time()
    n_ok = 0
    fh = rows_path.open("a", encoding="utf-8")
    try:
        for n, iid in enumerate(iids, 1):
            if iid in done:
                continue
            w = None
            try:
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}

                per_window = {}
                for nw in WINDOWS:
                    files = window_files(allf, nw)
                    fset = set(files)
                    ordered = order_global(allf, fset, drop_test=True)
                    keys = [(f["path"], f["qname"]) for f in ordered]
                    gold_in_window = sum(1 for t in targets if t[0] in fset)
                    hits = {}
                    for k in KS:
                        hits[str(k)] = len(set(keys[:k]) & targets)
                    per_window[str(nw)] = {
                        "gold_in_window": gold_in_window,
                        "n_cand": len(keys),
                        "hits": hits,
                    }
                row = {"iid": iid, "n_gold": len(targets), "per_window": per_window}
                fh.write(json.dumps(row, ensure_ascii=False) + NL)
                fh.flush()
                n_ok += 1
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
                gc.collect()
            if n % LOGEVERY == 0:
                cur = memguard.check(note="window-budget-surface")
                print("  %3d/%d  RSS=%.0fMB  Pool._cache=%d  %.0fs"
                      % (n, len(iids), cur, len(P0.Pool._cache), time.time() - t0),
                      flush=True)
    finally:
        fh.close()

    # ---- 汇总（按 iid 去重，防续跑重复行）----
    rows_by_iid, n_lines = {}, 0
    with rows_path.open(encoding="utf-8") as f:
        for line in f:
            n_lines += 1
            try:
                r = json.loads(line)
            except Exception:
                continue
            if "iid" in r:
                rows_by_iid[r["iid"]] = r
    rows = list(rows_by_iid.values())
    if n_lines != len(rows):
        print("!! 有 %d 行重复，已去重为 %d 题" % (n_lines - len(rows), len(rows)))

    tot_gold = sum(r["n_gold"] for r in rows)
    n_evaluable = sum(1 for r in rows if r["n_gold"] > 0)
    surface = {}
    for nw in WINDOWS:
        col = {}
        for k in KS:
            h = sum(r["per_window"][str(nw)]["hits"][str(k)] for r in rows)
            hit_tasks = sum(1 for r in rows
                            if r["n_gold"] > 0 and r["per_window"][str(nw)]["hits"][str(k)] > 0)
            col[str(k)] = {"hits": h,
                           "micro_recall": round(h / tot_gold, 6) if tot_gold else None,
                           "hit_rate_294": round(hit_tasks / n_evaluable, 6) if n_evaluable else None}
        gwin = sum(r["per_window"][str(nw)]["gold_in_window"] for r in rows)
        col["gold_in_window"] = gwin
        col["window_ceiling"] = round(gwin / tot_gold, 6) if tot_gold else None
        col["n_cand_mean"] = round(
            sum(r["per_window"][str(nw)]["n_cand"] for r in rows) / len(rows), 1) if rows else None
        surface[str(nw)] = col

    summary = {
        "meta": {
            "n_tasks": len(rows), "gold_total": tot_gold,
            "n_evaluable": n_evaluable, "n_non_evaluable": len(rows) - n_evaluable,
            "windows": list(WINDOWS), "ks": list(KS),
            "wall_s": round(time.time() - t0, 1),
            "caliber": "W2 窗口 + global 序 + 剔测试 + S1 gold；零模型调用；与 2x2 基线同源",
            "note": "同一 allf 复用所有窗口值，故窗口间差异只来自 file_window，不混入重建噪声",
        },
        "surface": surface,
    }
    with (outdir / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)

    # ---- 人读曲面表 ----
    lines = []
    lines.append("# 窗口 x 预算 召回曲面（零模型调用）")
    lines.append("")
    lines.append("题数 %d  gold_total=%d  可评价=%d  Micro 分母=%d  Hit 分母=%d"
                 % (len(rows), tot_gold, n_evaluable, tot_gold, n_evaluable))
    lines.append("")
    lines.append("## 各窗口的召回天花板（窗口内 gold / 372）")
    lines.append("")
    lines.append("| file_window | 窗口内 gold | 天花板 | 候选中位规模 |")
    lines.append("|---|---|---|---|")
    for nw in WINDOWS:
        c = surface[str(nw)]
        lines.append("| %d | %d | %.4f | %.1f |" % (
            nw, c["gold_in_window"], c["window_ceiling"], c["n_cand_mean"]))
    lines.append("")
    for k in (6, 10, 20, 50, 100, 200, 400):
        lines.append("## K=%d 时各窗口的 Micro Recall" % k)
        lines.append("")
        lines.append("| file_window | Micro Recall | 命中 gold | Hit@K(294) |")
        lines.append("|---|---|---|---|")
        for nw in WINDOWS:
            c = surface[str(nw)][str(k)]
            lines.append("| %d | %.4f | %d | %.4f |" % (
                nw, c["micro_recall"], c["hits"], c["hit_rate_294"]))
        lines.append("")
    (outdir / "surface.txt").write_text(NL.join(lines) + NL, encoding="utf-8")

    print()
    print("完成 %d 题，gold %d，耗时 %.0fs" % (len(rows), tot_gold, time.time() - t0))
    print("%-12s %10s %10s %10s %10s %10s" % ("window", "K=6", "K=10", "K=20", "K=100", "ceiling"))
    for nw in WINDOWS:
        c = surface[str(nw)]
        print("%-12d %10.4f %10.4f %10.4f %10.4f %10.4f" % (
            nw, c["6"]["micro_recall"], c["10"]["micro_recall"],
            c["20"]["micro_recall"], c["100"]["micro_recall"], c["window_ceiling"]))
    print()
    print("summary -> %s" % (outdir / "summary.json"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    memguard.watch()
    run(args)


if __name__ == "__main__":
    main()
