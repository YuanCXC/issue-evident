"""三检查策略同口径同预算对照（P6）。零模型调用、零网络。

为什么需要这个脚本
------------------
上一轮（task-22）的 per_task 里 cost 是**整个候选池**的规模，
不是前 K 次检查的实际读入量。用户要的是「相同检查及展示预算下的
质量与成本表现」，所以必须重算：**排完序后取前 K 个函数，累加它们的
词元数**，这才是真实读入成本。

三策略（用户指定，不得增删）
---------------------------
  P0  W2 窗口 + 文件块拼接序      （真实生产历史基线）
  P1  W2 窗口 + 全局函数排名      （读序修复，剔测试文件）
  P2  W1 窗口 + 全局函数排名      （换窗口，剔测试文件）

W1 = p0.s0_paths[:15]，四路 RRF 文件序
W2 = allf 里首次出现的 15 个文件（生产实际用的 build_candidates 口径）

关键设计：P0 与 P1 只差函数检查顺序（同窗口），P1 与 P2 只差窗口（同顺序）。
这样两个配对检验各自只有**一个变量**在动，归因才干净。

六层指标（用户指定顺序）
------------------------
  1 文件覆盖        gold 文件落在窗口里的题数（分母 300）
  2 函数候选可选性  窗口内函数全集里包含多少 gold（分母 372）
  3 实际前 K 读取   前 K 个函数里命中多少 gold（分母 372）
  4 真实函数命中率  按题统计的 recall
  5 多 gold 完整     m>=2 的题里前 K 覆盖该题全部 gold（分母 63）
  6 上下文成本      前 K 词元、前 K 覆盖文件数

第 6 层是本脚本相对上一轮的核心新增：**前 K 词元**用 allf 的 n_tok 累加
（n_tok 即 tokenize_text 口径），**前 K 覆盖文件数**直接对应用户提的
「跨文件探索 vs 文件内深入」权衡。

用法
----
    python scripts/2026-11-12-m8-check-strategies.py --limit 300
    python scripts/2026-11-12-m8-check-strategies.py --limit 20 --outdir scratch/smoke"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import p1_access as P1mod
import pool as P0mod

WINDOW = 15
KS = (6, 10, 20)
CACHE_EVERY = 25

# 三策略（用户指定的 P0/P1/P2），外加一个**归因用隔离臂** P1n。
# P1n = W2 + 全局序 + 不剔测试文件。
# 存在的理由：P1 相对 P0 同时动了两个变量（顺序 + 剔测试），
# 若不隔离就无法说清 p 值来自哪一项。P1n 与 P1 只差剔不剔测试，
# 与 P0 只差顺序，这样两两相减能各自归因。
# **P1n 不进三策略主表，只用于归因说明。**
STRATS = ("P0", "P1", "P2")
AUX = ("P1n",)


def w2_files(allf, window=WINDOW):
    """W2：全仓函数序里首次出现的 window 个文件（生产实际口径）。"""
    files, seen = [], set()
    for f in allf:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= window:
            break
    return files


def w1_files(p0, window=WINDOW):
    """W1：四路 RRF 文件序（s0_paths）前 window 个。"""
    return list(p0.s0_paths[:window])


def is_test(path):
    """测试文件判定。**复用 pool 的唯一实现**，不自己写。"""
    return P0mod._is_test_path(path)


def order_block(allf, files):
    """P0：文件块拼接序。

    按文件在给定列表里的顺序，文件内按 s0_rank 升序。
    这正是 m8_constraint_adaptive.build_candidates 产出的 seeds 顺序，
    也是此前生产实际使用的检查顺序。

    **P0 不剔除测试文件**：它是历史基线，故意保留原样，
    这样才能测出「读序缺陷」的真实影响。是否剔测试留到 P1 体现。
    """
    by_path = {}
    for f in allf:
        by_path.setdefault(f["path"], []).append(f)
    out = []
    for p in files:
        fs = by_path.get(p) or []
        fs.sort(key=lambda f: (f["s0_rank"], f["qname"]))
        out.extend(fs)
    return out


def order_global(allf, files, drop_test=True):
    """P1/P2：全局函数排名序。

    候选文件集里全部函数，剔除测试文件，按全局 s0_rank 升序。
    s0_rank 是全仓函数序里的名次，所以这是「跳着读」——
    同一文件的函数会被其他文件的函数隔开，这正是与 P0 的结构差异。
    """
    fset = set(files)
    out = [f for f in allf
           if f["path"] in fset and (not drop_test or not is_test(f["path"]))]
    out.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
    return out


def head_cost(funcs, k):
    """前 K 个函数的真实读入成本。**这是本脚本相对上一轮的核心新增。**

    词元数直接用 allf 的 n_tok（即 tokenize_text 口径），不做二次分词，
    避免与 BM25 侧口径不一致。
    文件数 = 前 K 个函数覆盖了多少个不同文件，
    直接对应用户提的「跨文件探索 vs 文件内深入」。
    """
    head = funcs[:k]
    toks = sum(int(f.get("n_tok") or 0) for f in head)
    paths = {f["path"] for f in head}
    return {"n_funcs": len(head), "tokens": toks, "n_files": len(paths)}


def head_hits(funcs, targets, k):
    """前 K 个函数命中多少 gold（返回命中数与 gold 总数）。"""
    head = {(f["path"], f["qname"]) for f in funcs[:k]}
    hit = sum(1 for t in targets if tuple(t) in head)
    return hit, len(targets)


def pool_coverage(allf, files):
    """窗口内函数全集里包含多少 gold（第 2 层）。

    注意这与「文件覆盖」不同：文件进窗口了，但该文件里某个 gold 函数
    是否真的在 allf 里（即被解析成独立函数单元）是另一回事。
    """
    fset = set(files)
    names = {(f["path"], f["qname"]) for f in allf if f["path"] in fset}
    return names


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


def mcnemar_tagged(hits_x, hits_y, x_name, y_name, k):
    """任务级配对 McNemar。返回带**臂名标注**的结果。

    上一轮报告里 p=0.0654 同时出现在两个不同对比里，造成混淆，
    所以这里把 x_name / y_name 直接写进返回结构，打印时一起输出。

    hits_*[iid][k] 为该题在臂下「前 K 覆盖该题全部 gold」的 0/1。
    """
    only_x = only_y = 0
    for iid in hits_x:
        hx = hits_x[iid].get(k, 0)
        hy = hits_y[iid].get(k, 0)
        if hx and not hy:
            only_x += 1
        elif hy and not hx:
            only_y += 1
    n = only_x + only_y
    return {
        "compare": "%s vs %s" % (x_name, y_name),
        "k": k,
        "only_%s" % x_name: only_x,
        "only_%s" % y_name: only_y,
        "n_discordant": n,
        "p_two_sided": round(exact_binom_two_sided(only_x, n), 4) if n else None,
    }


def full_set_diff(hits_x, hits_y, x_name, y_name, k):
    """多 gold 完整覆盖的配对差集（四格表）。"""
    both = only_x = only_y = neither = 0
    for iid in hits_x:
        hx = hits_x[iid].get(k, 0)
        hy = hits_y[iid].get(k, 0)
        if hx and hy:
            both += 1
        elif hx and not hy:
            only_x += 1
        elif hy and not hx:
            only_y += 1
        else:
            neither += 1
    return {"compare": "%s vs %s" % (x_name, y_name), "k": k,
            "both": both, "only_%s" % x_name: only_x,
            "only_%s" % y_name: only_y, "neither": neither}


def run(args):
    gold = E.load_gold(P0mod.lite_ids())
    iids = sorted(gold)
    if args.limit:
        iids = iids[: args.limit]
    print("题数: %d   WINDOW=%d   KS=%s" % (len(iids), WINDOW, list(KS)))
    print("=" * 96)

    # 逐臂累积
    agg = {s: {"covered": 0, "tasks": 0,
               "pool_gold": 0, "gold_total": 0,
               "hit": {k: 0 for k in KS},
               "multi_full": 0, "multi_tasks": 0,
               "cost": {k: {"tokens": 0, "n_files": 0, "n_funcs": 0}
                        for k in KS}} for s in (STRATS + AUX)}
    # 任务级 0/1 命中表（供 McNemar）
    task_hit = {s: {} for s in (STRATS + AUX)}
    # 多 gold 子集的任务级表（供差集）
    multi_hit = {s: {} for s in (STRATS + AUX)}
    # 前 K 覆盖文件数（逐题，供跨文件 vs 文件内深入的分析）
    head_files = {s: {k: [] for k in KS} for s in (STRATS + AUX)}

    t0 = time.time()
    for idx, iid in enumerate(iids, 1):
        try:
            terms, text = P0mod.issue_terms(iid)
        except Exception as exc:
            print("  [skip] %s: %s" % (iid, exc))
            continue
        w = None
        try:
            w = P1mod.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            allf = w.all_functions()
            w1 = w1_files(w._p0)
            w2 = w2_files(allf)
            orders = {
                "P0": order_block(allf, w2),
                "P1": order_global(allf, w2),
                "P2": order_global(allf, w1),
                "P1n": order_global(allf, w2, drop_test=False),
            }
            g = gold.get(iid) or {}
            targets = [tuple(t) for t in (g.get("targets") or [])]
            gfiles = set(g.get("gold_files") or [])
            m = int(g.get("m") or 0)
            is_multi = (m >= 2)

            for s in (STRATS + AUX):
                a = agg[s]
                files = w1 if s == "P2" else w2
                a["covered"] += int(bool(gfiles & set(files)))
                a["tasks"] += 1
                a["gold_total"] += len(targets)
                pnames = pool_coverage(allf, files)
                a["pool_gold"] += sum(1 for t in targets if t in pnames)
                hits = {}
                for k in KS:
                    h, _t = head_hits(orders[s], targets, k)
                    hits[k] = h
                    a["hit"][k] += h
                    c = head_cost(orders[s], k)
                    a["cost"][k]["tokens"] += c["tokens"]
                    a["cost"][k]["n_files"] += c["n_files"]
                    a["cost"][k]["n_funcs"] += c["n_funcs"]
                    head_files[s][k].append(c["n_files"])
                kfull = max(KS)
                ok_all = {k: int(hits[k] == len(targets) and len(targets) > 0)
                          for k in KS}
                task_hit[s][iid] = ok_all
                if is_multi:
                    a["multi_tasks"] += 1
                    a["multi_full"] += ok_all[kfull]
                    multi_hit[s][iid] = ok_all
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
        if idx % CACHE_EVERY == 0:
            print("  [%d/%d] Pool._cache=%d  %.1fs"
                  % (idx, len(iids), len(P0mod.Pool._cache), time.time() - t0))

    wall = round(time.time() - t0, 1)
    n_tasks = agg["P0"]["tasks"]

    summary = {"meta": {
        "n_tasks": n_tasks,
        "window": WINDOW,
        "ks": list(KS),
        "wall_s": wall,
        "strategies": {
            "P0": "W2 窗口 + 文件块拼接序（真实生产历史基线，不剔测试）",
            "P1": "W2 窗口 + 全局函数排名 + 剔除测试文件",
            "P2": "W1 窗口 + 全局函数排名 + 剔除测试文件",
        },
        "cost_note": ("前 K 词元 = 前 K 个函数的 n_tok 累加（tokenize_text 口径）；",
                      "前 K 文件数 = 前 K 个函数覆盖的不同文件数"),
    }}

    gold_total = agg["P0"]["gold_total"]
    for s in (STRATS + AUX):
        a = agg[s]
        r = {
            "n_tasks": a["tasks"],
            # 第 1 层
            "L1_file_coverage": "%d/%d" % (a["covered"], a["tasks"]),
            "L1_file_coverage_rate": (round(a["covered"] / a["tasks"], 4)
                                      if a["tasks"] else None),
            # 第 2 层
            "L2_pool_gold": "%d/%d" % (a["pool_gold"], a["gold_total"]),
            "L2_pool_gold_rate": (round(a["pool_gold"] / a["gold_total"], 4)
                                  if a["gold_total"] else None),
            # 第 5 层
            "L5_multi_full": "%d/%d" % (a["multi_full"], a["multi_tasks"]),
            "L5_multi_full_rate": (round(a["multi_full"] / a["multi_tasks"], 4)
                                   if a["multi_tasks"] else None),
        }
        for k in KS:
            # 第 3 层
            r["L3_hit@%d" % k] = "%d/%d" % (a["hit"][k], a["gold_total"])
            r["L3_hit@%d_rate" % k] = (round(a["hit"][k] / a["gold_total"], 4)
                                       if a["gold_total"] else None)
            # 第 6 层
            r["L6_tokens@%d" % k] = a["cost"][k]["tokens"]
            r["L6_avg_tokens@%d" % k] = (round(a["cost"][k]["tokens"] / a["tasks"], 1)
                                         if a["tasks"] else None)
            r["L6_avg_files@%d" % k] = (round(a["cost"][k]["n_files"] / a["tasks"], 2)
                                        if a["tasks"] else None)
        summary[s] = r

    summary["L4_recall_note"] = ("L3 即按 gold 总数计的命中率（第 3 层）；",
                                 "第 4 层按题统计的 recall 见 per_task 与 L5")

    # 配对检验：P1 vs P0（读序效应）、P2 vs P1（窗口效应）
    summary["mcnemar"] = {}
    for pair in (("P1", "P0"), ("P2", "P1"),
                 # 归因用：把 P1 vs P0 的两变量拆开
                 ("P1n", "P0"), ("P1", "P1n")):
        x, y = pair
        key = "%s_vs_%s" % (x, y)
        summary["mcnemar"][key] = {}
        for k in KS:
            summary["mcnemar"][key]["k%d" % k] = mcnemar_tagged(
                task_hit[x], task_hit[y], x, y, k)

    # 多 gold 完整覆盖的配对差集（用户点名要的那个反直觉现象）
    summary["multi_full_diff"] = {}
    for pair in (("P1", "P0"), ("P2", "P1"), ("P1n", "P0")):
        x, y = pair
        summary["multi_full_diff"]["%s_vs_%s" % (x, y)] = full_set_diff(
            multi_hit[x], multi_hit[y], x, y, max(KS))

    # 前 K 覆盖文件数的均值（跨文件 vs 文件内深入）
    summary["head_files_mean"] = {}
    for s in (STRATS + AUX):
        summary["head_files_mean"][s] = {
            "k%d" % k: (round(sum(head_files[s][k]) / len(head_files[s][k]), 2)
                        if head_files[s][k] else None) for k in KS}

    outdir = Path(args.outdir) if args.outdir else (
        ROOT / "runs/early-probes/009-mechanism-library"
        / ("%s-check-strategies" % time.strftime("%Y%m%dT%H%M%S")))
    outdir.mkdir(parents=True, exist_ok=True)
    with (outdir / "per_task.jsonl").open("w", encoding="utf-8") as f:
        for s in STRATS:
            for iid, v in task_hit[s].items():
                f.write(json.dumps({"strategy": s, "iid": iid, "full": v},
                                   ensure_ascii=False) + "\n")
    (outdir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    print_summary(summary)
    print()
    print("已写:", outdir)
    return 0


def print_summary(s):
    m = s["meta"]
    print()
    print("=" * 104)
    print("三策略对照  (n_tasks=%d, WINDOW=%d, gold 分母=%s)"
          % (m["n_tasks"], m["window"], s["P0"]["L3_hit@20"].split("/")[1]))
    print("=" * 104)
    print("策略定义：")
    for k, v in m["strategies"].items():
        print("  %-3s %s" % (k, v))
    print()

    print("第 1 层 文件覆盖（gold 文件落在窗口里的题数 / %d）" % m["n_tasks"])
    for st in STRATS:
        print("  %-3s %-12s (%.4f)" % (st, s[st]["L1_file_coverage"],
                                       s[st]["L1_file_coverage_rate"]))
    print()

    tot = s["P0"]["L3_hit@20"].split("/")[1]
    print("第 2 层 函数候选可选性（窗口内函数全集含多少 gold / %s）" % tot)
    for st in STRATS:
        print("  %-3s %-12s (%.4f)" % (st, s[st]["L2_pool_gold"],
                                       s[st]["L2_pool_gold_rate"]))
    print()

    print("第 3 层 实际前 K 读取（前 K 个函数命中 gold / %s）" % tot)
    print("  %-4s %-14s %-14s %-14s" % ("策略", "K=6", "K=10", "K=20"))
    for st in STRATS:
        print("  %-4s %-14s %-14s %-14s" % (
            st,
            "%s (%.4f)" % (s[st]["L3_hit@6"], s[st]["L3_hit@6_rate"]),
            "%s (%.4f)" % (s[st]["L3_hit@10"], s[st]["L3_hit@10_rate"]),
            "%s (%.4f)" % (s[st]["L3_hit@20"], s[st]["L3_hit@20_rate"])))
    print()

    print("第 5 层 多 gold 完整覆盖（m>=2 的题里前 K 覆盖全部 gold）")
    for st in STRATS:
        print("  %-3s %-12s (%.4f)" % (st, s[st]["L5_multi_full"],
                                       s[st]["L5_multi_full_rate"]))
    print()

    print("第 6 层 上下文成本（前 K 词元 / 前 K 覆盖文件数，均为逐题均值）")
    print("  %-4s %-16s %-16s %-16s" % ("策略", "K=6", "K=10", "K=20"))
    for st in STRATS:
        cells = []
        for k in KS:
            cells.append("%s tok / %.1f 文件" % (
                format(s[st]["L6_avg_tokens@%d" % k], ",.0f"),
                s[st]["L6_avg_files@%d" % k]))
        print("  %-4s %-16s %-16s %-16s" % (st, cells[0], cells[1], cells[2]))
    print()

    print("-" * 104)
    print("配对 McNemar（任务级，判据=前 K 覆盖该题全部 gold）")
    print("-" * 104)
    for key, blocks in s["mcnemar"].items():
        for kk in ("k6", "k10", "k20"):
            v = blocks[kk]
            print("  %-14s %-4s  %s独有=%-3d  %s独有=%-3d  不一致=%-3d  p=%s"
                  % (v["compare"], kk,
                     key.split("_vs_")[0], v.get("only_" + key.split("_vs_")[0], 0),
                     key.split("_vs_")[1], v.get("only_" + key.split("_vs_")[1], 0),
                     v["n_discordant"], v["p_two_sided"]))
    print()

    print("-" * 104)
    print("多 gold 完整覆盖的配对差集（K=%d）" % max(KS))
    print("-" * 104)
    for key, v in s["multi_full_diff"].items():
        xs, ys = key.split("_vs_")
        print("  %-14s 都全收=%-3d  只%s=%-3d  只%s=%-3d  都不全收=%-3d"
              % (v["compare"], v["both"], xs, v.get("only_" + xs, 0),
                 ys, v.get("only_" + ys, 0), v["neither"]))
    print()

    # ---- 归因：拆开顺序效应与剔测试效应 ----
    print("-" * 104)
    print("归因拆解（P1 vs P0 同时动了两个变量，故单列隔离臂 P1n）")
    print("-" * 104)
    a = s["P1n"]
    print("  P1n = W2 + 全局序 + **不**剔测试（隔离臂，不进三策略主表）")
    print("    L2 可选性 %s   L3 K=10 %s   L5 多gold %s" % (
        a["L2_pool_gold"], a["L3_hit@10"], a["L5_multi_full"]))
    print("    前K覆盖文件数 K=10 = %s" % s["head_files_mean"]["P1n"]["k10"])
    print()
    print("  归因链条：")
    for lbl, key in (("纯读序效应   P1n vs P0", "P1n_vs_P0"),
                     ("纯剔测试效应 P1 vs P1n", "P1_vs_P1n"),
                     ("合计         P1 vs P0", "P1_vs_P0")):
        v = s["mcnemar"][key]["k10"]
        xs, ys = key.split("_vs_")
        print("    %-22s  %s独有=%-3d %s独有=%-3d p=%-8s" % (
            lbl, xs, v.get("only_" + xs, 0), ys, v.get("only_" + ys, 0),
            v["p_two_sided"]))
    print()

    print("-" * 104)
    print("前 K 覆盖文件数（解释「跨文件探索 vs 文件内深入」）")
    print("-" * 104)
    print("  %-4s %-10s %-10s %-10s" % ("策略", "K=6", "K=10", "K=20"))
    for st in (STRATS + AUX):
        h = s["head_files_mean"][st]
        print("  %-4s %-10s %-10s %-10s" % (st, h["k6"], h["k10"], h["k20"]))
    print("=" * 104)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
