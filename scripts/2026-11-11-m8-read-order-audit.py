# -*- coding: utf-8 -*-
"""§4.22 读序审计：系统真实补齐序是什么、为什么、以及修补方向。

零模型调用。复现协议 §4.22 的全部读数。

用法：
  python scripts/2026-11-11-m8-read-order-audit.py --verify     # 核对读序构造
  python scripts/2026-11-11-m8-read-order-audit.py --curves     # 曲线 + McNemar
  python scripts/2026-11-11-m8-read-order-audit.py --rebuild    # 重建 order-cache

依赖：
  runs/early-probes/009-mechanism-library/20261111T1605-budget-zero/
    tasks.jsonl    预算实验逐题记录（K=6/8/10/15/20，走 M8A2 真实代码路径）
    order-cache.json  每题的文件序与三种候选序（--rebuild 生成）

**内存注意**：本脚本不加载 symidx300.pkl（449 MB）。只走 P1World，
单进程峰值约 1.2 GB。请勿并行开多个实例。
"""
import argparse, json, sys, collections, math, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

RUN = ROOT / "runs/early-probes/009-mechanism-library/20261111T1605-budget-zero"
TASKS = RUN / "tasks.jsonl"
CACHE = RUN / "order-cache.json"
FR = RUN.parent / "20261110T1920-s2a3-firstread300/tasks.jsonl"

TESTSEG = {"tests", "test", "testing"}


def is_test(path):
    """结构型测试实体判定：路径段 / 文件名，零源码证据。"""
    segs = path.split("/")
    if any(s in TESTSEG for s in segs[:-1]):
        return True
    b = segs[-1]
    return (b.startswith("test_") or b.endswith("_test.py")
            or b == "test.py" or b.startswith("conftest"))


def load_tasks():
    by = {}
    for line in open(TASKS, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        by.setdefault(r["iid"], {})[r["budget"]] = r
    return by


def build_cache(limit=None, every=20):
    """对每题构造窗口文件序与三种候选序，写 order-cache.json。

    fb   = 文件块拼接（build_candidates 的现行 seeds 顺序）
    win  = 窗口内全部函数按 s0_rank
    glob = 全仓函数按 s0_rank（= 朴素 BM25）
    """
    first = {r["iid"]: r for r in
             (json.loads(l) for l in open(FR, encoding="utf-8")) if r.get("n_read")}
    iids = list(first) if limit is None else list(first)[:limit]
    out, t0 = {}, time.time()
    for n, iid in enumerate(iids, 1):
        terms, _text = P0.issue_terms(iid)
        try:
            w = P1.P1World(iid)
            w.build(terms)
        except Exception as exc:
            out[iid] = {"err": str(exc)[:80]}
            continue
        allf = w.all_functions()
        files, seen = [], set()
        for f in allf:
            if f["path"] not in seen:
                seen.add(f["path"])
                files.append(f["path"])
            if len(files) >= 15:
                break
        win = set(files)
        fb = []
        for p in files:
            fb.extend((f["path"], f["qname"]) for f in w.by_file(p))
        out[iid] = {
            "files": files,
            "fb": fb[:40],
            "win": [(f["path"], f["qname"]) for f in allf if f["path"] in win][:40],
            "glob": [(f["path"], f["qname"]) for f in allf][:40],
            "base": [list(k) for k in first[iid]["read_keys"]],
        }
        del w, allf
        if n % every == 0:
            print("  %d/%d  %.0fs" % (n, len(iids), time.time() - t0), flush=True)
            CACHE.write_text(json.dumps(out), encoding="utf-8")
    CACHE.write_text(json.dumps(out), encoding="utf-8")
    print("done %d  %.0fs" % (len(out), time.time() - t0))


def cmd_verify(by, cache):
    """核对：系统真实读序 == 文件块序（不是 shortlist 的 BM25 序）。"""
    print("== 核对 1：读序构造 ==")
    res, n = collections.Counter(), 0
    for iid, bd in by.items():
        if iid not in cache or "err" in cache[iid] or 20 not in bd:
            continue
        real = [tuple(k) for k in bd[20]["read_keys"]]
        if len(real) < 20:
            continue
        n += 1
        base, bs = list(real[:1]), set(real[:1])
        for key in ("fb", "win", "glob"):
            seq = [tuple(k) for k in cache[iid][key]]
            order = base + [k for k in seq if k not in bs]
            res[key + "_exact"] += order[:len(real)] == real
            res[key + "_first5"] += order[:5] == real[:5]
    print("  参与核对 %d 题" % n)
    for k in sorted(res):
        print("    %-16s %d / %d" % (k, res[k], n))

    print()
    print("== 核对 2：生产路径一致性（K=6 vs 首轮 300 题） ==")
    first = {r["iid"]: r for r in
             (json.loads(l) for l in open(FR, encoding="utf-8")) if r.get("n_read")}
    same = diff = 0
    for iid, bd in by.items():
        if iid not in first or 6 not in bd:
            continue
        a = [tuple(k) for k in first[iid]["read_keys"]]
        b = [tuple(k) for k in bd[6]["read_keys"]]
        same += a == b
        diff += a != b
    print("    逐位相同 %d / 不同 %d" % (same, diff))


def cmd_curves(by, cache):
    """曲线 + 配对 McNemar。"""
    gold = E.load_gold(P0.lite_ids())
    KS = [6, 8, 10, 15, 20, 25, 30]
    iids = [i for i in by
            if all(b in by[i] for b in (6, 8, 10, 15, 20))
            and i in cache and "err" not in cache[i]
            and (gold.get(i) or {}).get("targets")]
    tot = 0
    hit = collections.defaultdict(dict)
    for iid in iids:
        tg = {tuple(t) for t in gold[iid]["targets"]}
        tot += len(tg)
        v = cache[iid]
        base, bs = [tuple(k) for k in v["base"]], {tuple(k) for k in v["base"]}
        fb = [tuple(k) for k in v["fb"]]
        win = [tuple(k) for k in v["win"]]
        glob = [tuple(k) for k in v["glob"]]
        combos = {
            "fb": fb,
            "fb_p": [k for k in fb if not is_test(k[0])],
            "win_p": [k for k in win if not is_test(k[0])],
            "glob": glob,
        }
        for a, seq in combos.items():
            order = base + [k for k in seq if k not in bs]
            for K in KS:
                hit[(a, K)][iid] = len(set(order[:K]) & tg)

    print("== 曲线 ==  题数 %d，gold %d" % (len(iids), tot))
    print("%-8s" % "臂" + "".join("%8s" % ("K=%d" % K) for K in KS))
    for a in ("fb", "fb_p", "win_p", "glob"):
        print("%-8s" % a + "".join(
            "%7.1f%%" % (100 * sum(hit[(a, K)].values()) / tot) for K in KS))

    def mc(x, y, K):
        w = l = t = 0
        for iid in iids:
            A, B = hit[(x, K)][iid], hit[(y, K)][iid]
            if A > B:
                w += 1
            elif A < B:
                l += 1
            else:
                t += 1
        n = w + l
        p = 1.0 if n == 0 else min(
            1.0, sum(math.comb(n, i) for i in range(min(w, l) + 1)) / 2 ** n * 2)
        return w, l, t, p

    print()
    print("== 配对 McNemar（精确双侧） ==")
    for K in (10, 20, 30):
        for x, y in (("win_p", "fb"), ("fb", "glob")):
            w, l, t, p = mc(x, y, K)
            print("  K=%-3d %-6s vs %-5s 赢%3d / 输%3d / 平%3d  p=%.4f"
                  % (K, x, y, w, l, t, p))

    print()
    print("== 真实召回曲线（取自预算实验，走生产代码路径） ==")
    BUD = [6, 8, 10, 15, 20]
    agg, viol, tt = collections.Counter(), 0, 0
    for iid in iids:
        tg = {tuple(t) for t in gold[iid]["targets"]}
        tt += len(tg)
        vals = []
        for K in BUD:
            rk = [tuple(k) for k in by[iid][K]["read_keys"]]
            agg[K] += len(set(rk) & tg)
            vals.append(len(set(rk) & tg))
        if any(vals[i + 1] < vals[i] for i in range(len(vals) - 1)):
            viol += 1
    for K in BUD:
        print("    K=%-3d %6.2f%%" % (K, 100 * agg[K] / tt))
    print("  P-1 单调性：违反 %d / %d -> %s"
          % (viol, len(iids), "PASS" if viol == 0 else "FAIL"))
    d = 100 * (agg[15] - agg[6]) / tt
    print("  P-3：A15-A6 = %+.2fpp，门槛 >= +8pp -> %s"
          % (d, "PASS" if d >= 8 else "FAIL"))

    print()
    print("== 读名额的空间分布 ==")
    nf, ntest, nread, firsttest = collections.Counter(), 0, 0, 0
    for iid in iids:
        rk = [tuple(k) for k in by[iid][20]["read_keys"]]
        nread += len(rk)
        ntest += sum(1 for k in rk if is_test(k[0]))
        nf[len({p for p, _ in rk})] += 1
        if rk and is_test(rk[0][0]):
            firsttest += 1
    print("  前 20 读落在 1 个文件：%d / %d = %.1f%%"
          % (nf[1], len(iids), 100 * nf[1] / len(iids)))
    print("  测试实体占读名额 %.1f%%（%d/%d）"
          % (100 * ntest / nread, ntest, nread))
    print("  第 1 个读就是测试实体：%d / %d = %.1f%%"
          % (firsttest, len(iids), 100 * firsttest / len(iids)))
    for k in sorted(nf)[:6]:
        print("    %2d 个文件: %d 题" % (k, nf[k]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--curves", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    if not any([a.verify, a.curves, a.rebuild]):
        ap.error("至少给一个动作")
    if a.rebuild:
        build_cache(a.limit)
        return 0
    by = load_tasks()
    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    if a.verify:
        cmd_verify(by, cache)
    if a.curves:
        cmd_curves(by, cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
