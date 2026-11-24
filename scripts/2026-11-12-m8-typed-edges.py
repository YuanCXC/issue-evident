# -*- coding: utf-8 -*-
"""S2：只用 import + inherit 两类高可靠边做一跳扩展，测边精确率（零模型、零网络）。

要回答的问题
------------
§4.19.5 已测过 **call 边**做 edge-first：边精确率 3.66%（基线 0.801%，4.58 倍，CI 不重叠），
但做成排序后 9 赢 6 输 p=0.6072，不显著。
§4.32.6 给出三类边的解析率：import 62-89%（可靠）、inherit 中等（django 2868 条不可解析）、
call 仅 8-20%（只能当下界）。

**还没测过的是：只用 import + inherit 这两类高可靠边做一跳扩展**
（call 边解析率低，混进来会把「解析不出来」污染成「没有关系」）。

预注册判据（运行前冻结，不得事后放宽）
--------------------------------------
S2-1  import/inherit 受限扩展的边精确率 >= 10%（约 call 边 3.66% 的 2.7 倍）
      -> 值得做排序改动并进真实模型对照；否则**止损**。
S2-2  必须同时报 gold 绝对数与扩展池规模，不得只报精确率而不报分母
      （防止小分母假高）。

口径决定（必须随结果一起报，否则读数不可比）
--------------------------------------------
读集合怎么定：§4.19.5 的起点是「已核对事实的 target 函数」——那需要真实模型调用，
本轮零调用无法复现。故本脚本用**确定性代理读集合**：
全仓函数序（四路 RRF + 函数级 BM25 排出的 p0.functions）前 K 个。
K 取 6（M8 单轮 READ_BUDGET）与 16（多轮 4x4）。
**这是代理，不是 M8 的实际读集合**——M8 的读序由动作引擎决定。故本读数与 §4.19.5
不构成同一口径的复现，只能作**同类动作的相对比较**。

边精确率的分母：gold 落在扩展池里的个数 / 扩展池函数总数。
基线：「未读候选整体」= 全仓函数里没进读集合的那些，命中 gold 的比例。
这与 §4.19.5 的 0.801% 同构（那里是 129/16,112）。

**不可解析一律记「未知」**（§4.32.6 明令）：imports_unresolved / inherit_unresolved
逐题计数并汇总上报，**绝不把解析失败当作「没有这条边」**。

五条扩展路线（分别报，再报并集）
--------------------------------
  imp_fwd   读集合所在文件 **import 了谁** -> 那些文件的全部函数
  imp_rev   谁 **import 了**读集合所在文件 -> 那些文件的全部函数
  inh       读集合函数所在类 **继承的基类** -> 基类的全部方法
  all       上面三路的并集，再去掉已读
  call      call 边（同口径重算，用于同批对比，不引用历史 3.66%）

另报一个变体 all_outside_pool：并集里**不在 M8 候选池（前 F=15 文件）内**的部分。
理由是：若 gold 已在池内，扩展只是重排；真正新增的是池外那部分。

统计
----
* 逐题边精确率，且做**题目级 cluster bootstrap**（重抽题目，1000 次）给 95% CI。
* 与同批的 call 边精确率做**同口径**对比（call 边也在同一读集合上重算）。

用法
----
    python scripts/2026-11-12-m8-typed-edges.py
    python scripts/2026-11-12-m8-typed-edges.py --limit 30 --bootstrap 400
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import structgraph as SG

K_GRID = (6, 16)
"""代理读集合大小。6 = M8 单轮 READ_BUDGET；16 = 多轮 4 轮 x 4 读。"""

POOL_F_FILES = 15
"""M8 现行候选池口径（F15 x by_file[全部]），用于区分「池内重排」与「池外新增」。"""

BOOTSTRAP_N = 1000
BOOTSTRAP_SEED = 20261112

S2_1_THRESHOLD = 0.10
"""S2-1：import/inherit 受限扩展的边精确率门槛。"""


def _payload_cache_clear():
    """structgraph 的两个 lru_cache 按 snapshot 缓存全文件内容。

    maxsize=8 意味着最多 8 个快照的**全文**同时驻留，300 题跑下来会爆内存。
    每题结束清一次（代价是同一快照被多次使用时重读，Lite 里每快照对应题数中位为 1，
    复用收益本来就极小）。
    """
    SG._load_snapshot_payload.cache_clear()
    SG._load_class_units.cache_clear()


def top_files(funcs, n):
    """全仓函数序里前 n 个不同文件。"""
    out, seen = [], set()
    for f in funcs:
        p = f["path"]
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
        if len(out) >= n:
            break
    return out


def funcs_by_path(funcs):
    d = {}
    for f in funcs:
        d.setdefault(f["path"], []).append((f["path"], f["qname"]))
    return d


def gold_targets(iid, gold):
    return set(map(tuple, gold[iid]["targets"])) if iid in gold else set()


def run_task_all_k(iid, gold, ks):
    """一次建索引，对多个 K 各算一份读数。**gold 只在末尾 join。**

    为什么改成一次遍历：P1World.build + StructGraph + call_edges 合计约 20s/题，
    而它们与 K 无关。原实现按 (iid, K) 跑两遍，等于把 20s 付两次。
    """
    terms, _text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        p0 = w._p0
        funcs = p0.functions
        g = SG.StructGraph(p0)

        # ---------- 与 K 无关的量（只算一次）----------
        all_funcs = {(f["path"], f["qname"]) for f in funcs}
        pool_files = set(top_files(funcs, POOL_F_FILES))
        pool_funcs = {(f["path"], f["qname"]) for f in funcs if f["path"] in pool_files}
        path_funcs = {}
        for f in funcs:
            path_funcs.setdefault(f["path"], set()).add((f["path"], f["qname"]))
        cls_funcs = {}
        for f in funcs:
            if "." in f["qname"]:
                cls_funcs.setdefault(f["qname"].rsplit(".", 1)[0], set()).add(
                    (f["path"], f["qname"]))

        imp = g.import_edges()
        inh = g.inherit_edges()
        bases = {}
        for child, base in inh:
            bases.setdefault(child, set()).add(base)
        calls = g.call_edges(resolve=True)
        unk = {
            "imports_total": g._cnt["imports_total"],
            "imports_unresolved": g._cnt["imports_unresolved"],
            "inherit_unresolved": g._cnt["inherit_unresolved"],
            "n_inherit_edges": len(inh),
            "ast_parse_failed": g._cnt["ast_parse_failed"],
            "call_unresolved_names": g._cnt["call_unresolved"],
            "n_call_edges": len(calls),
        }
        G = gold_targets(iid, gold)

        outs = []
        for K in ks:
            # ---------- 读集合（代理）----------
            read = [(f["path"], f["qname"]) for f in funcs[:K]]
            read_set = set(read)
            read_files = {p for p, _ in read}
            unread = all_funcs - read_set

            fwd_files = {b for (a, b) in imp if a in read_files}
            imp_fwd = set().union(*[path_funcs.get(p, set()) for p in fwd_files])                 if fwd_files else set()
            rev_files = {a for (a, b) in imp if b in read_files}
            imp_rev = set().union(*[path_funcs.get(p, set()) for p in rev_files])                 if rev_files else set()

            read_cls = {qn.rsplit(".", 1)[0] for _p, qn in read if "." in qn}
            base_cls = set()
            for c in read_cls:
                base_cls |= bases.get(c, set())
            inh_exp = set().union(*[cls_funcs.get(c, set()) for c in base_cls])                 if base_cls else set()

            call_exp = {tuple(dst) for (src, dst) in calls
                        if tuple(src) in read_set and tuple(dst) not in read_set}

            def strip(s):
                return {x for x in s if x not in read_set}

            routes = {
                "imp_fwd": strip(imp_fwd),
                "imp_rev": strip(imp_rev),
                "inh": strip(inh_exp),
                "call": strip(call_exp),
            }
            routes["all"] = routes["imp_fwd"] | routes["imp_rev"] | routes["inh"]
            routes["all_outside_pool"] = routes["all"] - pool_funcs
            # 池内视角：排序改动只能重排**候选池内**的函数，池外的要先进池才有意义。
            # 这个口径才与「把边指向的候选提到 BM25 之前」（§4.19.5 的 edge-first）可比。
            routes["all_in_pool"] = routes["all"] & pool_funcs
            routes["call_in_pool"] = routes["call"] & pool_funcs
            routes["pool_unread"] = pool_funcs - read_set

            rec = {
                "iid": iid, "K": K,
                "n_funcs": len(funcs),
                "n_read": len(read_set),
                "n_read_files": len(read_files),
                "n_unread": len(unread),
                "n_pool_funcs": len(pool_funcs),
                "unread_gold": len(unread & G),
                "unknown": dict(unk, **{
                    "n_read_cls_without_resolvable_base": len(
                        [c for c in read_cls if not bases.get(c)]),
                }),
                "routes": {},
            }
            for name, s in routes.items():
                rec["routes"][name] = {"size": len(s), "gold": len(s & G)}
            outs.append(rec)
        return outs
    finally:
        w.close()
        _payload_cache_clear()


def pooled(rows, route):
    G = sum(r["routes"][route]["gold"] for r in rows)
    N = sum(r["routes"][route]["size"] for r in rows)
    return G, N, (G / N if N else None)


def boot_prec(rows, route, n):
    rng = random.Random(BOOTSTRAP_SEED)
    m = len(rows)
    if not m:
        return None
    vals = []
    for _ in range(n):
        sample = [rows[rng.randrange(m)] for _ in range(m)]
        G = sum(r["unread_gold"] if route == "baseline" else r["routes"][route]["gold"]
                for r in sample)
        N = sum(r["n_unread"] if route == "baseline" else r["routes"][route]["size"]
                for r in sample)
        if N:
            vals.append(G / N)
    if not vals:
        return None
    vals.sort()
    return [round(vals[int(0.025 * len(vals))], 5),
            round(vals[min(len(vals) - 1, int(0.975 * len(vals)))], 5)]


def boot_ratio(rows, route_a, route_b, n):
    """两条路线的 pooled 精确率之比的 bootstrap CI（同一次重抽，配对）。"""
    rng = random.Random(BOOTSTRAP_SEED)
    m = len(rows)
    vals = []
    for _ in range(n):
        sample = [rows[rng.randrange(m)] for _ in range(m)]

        def pr(route):
            if route == "baseline":
                G = sum(r["unread_gold"] for r in sample)
                N = sum(r["n_unread"] for r in sample)
            else:
                G = sum(r["routes"][route]["gold"] for r in sample)
                N = sum(r["routes"][route]["size"] for r in sample)
            return (G / N) if N else None

        x, y = pr(route_a), pr(route_b)
        if x is not None and y:
            vals.append(x / y)
    if not vals:
        return None
    vals.sort()
    return [round(vals[int(0.025 * len(vals))], 3),
            round(vals[min(len(vals) - 1, int(0.975 * len(vals)))], 3)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="0 = 全量 294 题")
    ap.add_argument("--outdir", default="")
    ap.add_argument("--bootstrap", type=int, default=BOOTSTRAP_N)
    a = ap.parse_args()

    out = Path(a.outdir) if a.outdir else ROOT / "runs/early-probes/2026-11-12-typed-edges"
    out.mkdir(parents=True, exist_ok=True)

    gold_all = E.load_gold(P0.lite_ids())
    iids = sorted(i for i, v in gold_all.items() if v["targets"])
    if a.limit:
        iids = iids[: a.limit]

    print("=" * 92)
    print("S2 边精确率：import + inherit 受限扩展（零模型、零网络）")
    print("题数=%d  K=%s  候选池 F=%d" % (len(iids), list(K_GRID), POOL_F_FILES))
    print("=" * 92)

    t0 = time.time()
    recs = []
    for n, iid in enumerate(iids, 1):
        try:
            outs = run_task_all_k(iid, gold_all, K_GRID)
        except Exception as e:
            import traceback
            traceback.print_exc()
            outs = [{"iid": iid, "K": K,
                     "error": "%s: %s" % (type(e).__name__, e)} for K in K_GRID]
        recs.extend(outs)
        if n % 10 == 0 or n == len(iids):
            print("  %3d/%d  %.0fs  Pool_cache=%d  lru=%s"
                  % (n, len(iids), time.time() - t0, len(P0.Pool._cache),
                     SG._load_snapshot_payload.cache_info().currsize), flush=True)

    ok = [r for r in recs if "error" not in r]
    errs = [r for r in recs if "error" in r]

    result = {"meta": {
        "n_tasks": len(iids), "n_ok": len(ok), "n_err": len(errs),
        "k_grid": list(K_GRID), "pool_f_files": POOL_F_FILES,
        "bootstrap_n": a.bootstrap, "bootstrap_seed": BOOTSTRAP_SEED,
        "wall_s": round(time.time() - t0, 1),
        "read_set_definition": "全仓函数序前 K 个（确定性代理；非 M8 实际读序）",
        "gold_source": "evaluate.load_gold -> targets['S1']（仅评测端 join）",
        "errors": [{"iid": r["iid"], "K": r["K"], "error": r["error"]}
                   for r in errs[:10]],
    }, "by_K": {}}

    for K in K_GRID:
        rows = [r for r in ok if r["K"] == K]
        blk = {
            "n_tasks": len(rows),
            "unread_total": sum(r["n_unread"] for r in rows),
            "unread_gold_total": sum(r["unread_gold"] for r in rows),
            "routes": {}, "unknown": {},
        }
        blk["baseline_rate"] = (blk["unread_gold_total"]
                                / max(1, blk["unread_total"]))
        base = blk["baseline_rate"]
        for route in ("imp_fwd", "imp_rev", "inh", "all",
                      "all_outside_pool", "all_in_pool",
                      "call", "call_in_pool", "pool_unread"):
            G, N, prec = pooled(rows, route)
            blk["routes"][route] = {
                "pool_size_total": N,
                "gold_total": G,
                "precision": (round(prec, 5) if prec is not None else None),
                "lift_vs_unread_baseline": (round(prec / base, 3)
                                            if prec and base else None),
                "precision_ci95": boot_prec(rows, route, a.bootstrap),
            }
        for route in ("imp_fwd", "imp_rev", "inh", "all", "all_outside_pool",
                      "all_in_pool"):
            blk["routes"][route]["ratio_vs_call"] = boot_ratio(
                rows, route, "call", a.bootstrap)
            blk["routes"][route]["ratio_vs_baseline"] = boot_ratio(
                rows, route, "baseline", a.bootstrap)
        for route in ("all_in_pool", "call_in_pool"):
            blk["routes"][route]["ratio_vs_pool_unread"] = boot_ratio(
                rows, route, "pool_unread", a.bootstrap)
        pu = blk["routes"]["pool_unread"]
        blk["pool_unread_rate"] = (round(pu["precision"], 5)
                                   if pu["precision"] is not None else None)
        blk["baseline_ci95"] = boot_prec(rows, "baseline", a.bootstrap)

        for key in ("imports_total", "imports_unresolved", "inherit_unresolved",
                    "n_inherit_edges", "ast_parse_failed",
                    "call_unresolved_names", "n_call_edges",
                    "n_read_cls_without_resolvable_base"):
            blk["unknown"][key] = sum(r["unknown"][key] for r in rows)
        it = blk["unknown"]["imports_total"]
        blk["unknown"]["import_resolve_rate"] = (
            round(1 - blk["unknown"]["imports_unresolved"] / it, 4) if it else None)

        blk["per_task"] = [{
            "iid": r["iid"], "n_funcs": r["n_funcs"], "n_read": r["n_read"],
            "n_unread": r["n_unread"], "unread_gold": r["unread_gold"],
            "routes": {k: dict(v) for k, v in r["routes"].items()},
        } for r in rows]
        result["by_K"][str(K)] = blk

    result["verdict"] = {}
    for K in K_GRID:
        blk = result["by_K"][str(K)]
        p = blk["routes"]["all"]["precision"]
        v = "PASS" if (p is not None and p >= S2_1_THRESHOLD) else "FAIL"
        result["verdict"]["K=%d" % K] = {
            "S2_1": {"result": v, "precision": p, "threshold": S2_1_THRESHOLD},
            "S2_2": {"gold_total": blk["routes"]["all"]["gold_total"],
                     "pool_size_total": blk["routes"]["all"]["pool_size_total"],
                     "note": "S2-2 要求同时报绝对量，见 routes 与 per_task"},
        }

    (out / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    for K in K_GRID:
        blk = result["by_K"][str(K)]
        print()
        print("=" * 92)
        print("K=%d  题数=%d   未读候选=%d 其中 gold=%d  基线率=%.4f%%"
              % (K, blk["n_tasks"], blk["unread_total"],
                 blk["unread_gold_total"], 100 * blk["baseline_rate"]))
        print("=" * 92)
        print("%-17s %10s %7s %11s %9s %-22s" % (
            "路线", "池规模", "gold", "精确率", "vs基线", "95% CI"))
        for route in ("imp_fwd", "imp_rev", "inh", "all", "all_outside_pool",
                      "all_in_pool", "call", "call_in_pool", "pool_unread"):
            d = blk["routes"][route]
            ci = d["precision_ci95"]
            print("%-17s %10d %7d %10s%% %8sx %-22s" % (
                route, d["pool_size_total"], d["gold_total"],
                ("%.3f" % (100 * d["precision"])) if d["precision"] is not None else "n/a",
                ("%.2f" % d["lift_vs_unread_baseline"]) if d["lift_vs_unread_baseline"] else "n/a",
                "[%.2f%%, %.2f%%]" % (100 * ci[0], 100 * ci[1]) if ci else "n/a"))
        print()
        print("  未读候选基线 95%% CI: %s" % (blk["baseline_ci95"],))
        print("  与 call 边的配对比值 CI:")
        for route in ("imp_fwd", "imp_rev", "inh", "all", "all_outside_pool",
                      "all_in_pool"):
            print("    %-17s vs call: %s"
                  % (route, blk["routes"][route]["ratio_vs_call"]))
        print("  池内口径（与 edge-first 排序改动可比）:")
        print("    池内未读候选基线率 = %s" % blk["pool_unread_rate"])
        for route in ("all_in_pool", "call_in_pool"):
            d = blk["routes"][route]
            print("    %-14s size=%d gold=%d prec=%s ratio_vs_pool_unread=%s"
                  % (route, d["pool_size_total"], d["gold_total"],
                     d["precision"], d.get("ratio_vs_pool_unread")))
        print("  未知（不可解析，一律不当「不存在」）:")
        u = blk["unknown"]
        print("    import 语句 %d / 不可解析 %d (解析率 %s)"
              % (u["imports_total"], u["imports_unresolved"], u["import_resolve_rate"]))
        print("    inherit 边 %d / 不可解析 %d"
              % (u["n_inherit_edges"], u["inherit_unresolved"]))
        print("    call 边 %d / 不可解析名 %d"
              % (u["n_call_edges"], u["call_unresolved_names"]))
        print("    读集合中「无任何可解析基类」的类数: %d"
              % u["n_read_cls_without_resolvable_base"])

    print()
    print("=" * 92)
    print("判据 S2-1（门槛：扩展池精确率 >= %.0f%%）" % (100 * S2_1_THRESHOLD))
    print("=" * 92)
    for K in K_GRID:
        v = result["verdict"]["K=%d" % K]
        print("  K=%2d  precision=%s  -> %s"
              % (K, v["S2_1"]["precision"], v["S2_1"]["result"]))
    print()
    print("-> %s" % (out / "result.json"))


if __name__ == "__main__":
    main()
