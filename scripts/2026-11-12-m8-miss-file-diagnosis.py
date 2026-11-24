# -*- coding: utf-8 -*-
"""诊断：gold 文件检索不到，原因是什么。

分四层归因，每层都是可机械判定的事实，不靠推测：

  L0 索引层   gold 文件是否在 self.paths 里（若无内容则根本没进索引，永远检索不到）
  L1 排序层   gold 文件在 s0_paths（4 路 RRF）里的名次分布
  L2 分路层   4 条单路（内容 BM25 / 路径 BM25 / 符号 / PRF）各自把 gold 排第几
              -> 定位是哪一路拖累，还是四路一致地差
  L3 信号层   issue 词项在 gold 文件里的覆盖，与 top1 文件对比
              -> 区分「排序问题」与「词汇里就没有这个文件」

只用 S1 口径的 gold_files 作评测标签；不读 patch / test_patch / FAIL_TO_PASS。
"""
import sys, json, math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1

WINDOW = 15


def rank_maps(p):
    """重算 s0_paths 的四条单路，返回 {路名: {path: 1-based rank}}。

    与 pool.py:122-158 逐条对齐。这里重算而不是改 pool.py，
    是因为诊断不应改动被测代码。
    """
    q = p._q
    qset = set(q)
    bm1 = P0.BM25(p.counters, p.lengths)
    s1 = bm1.score_query(q)
    rank1 = sorted(range(len(p.paths)), key=lambda i: (-s1[i], i))

    pc = [Counter(P0.tokenize_text(x)) for x in p.paths]
    bm2 = P0.BM25([Counter({t: 3 * c for t, c in x.items()}) for x in pc],
                  [max(1, 3 * sum(x.values())) for x in pc])
    s2 = bm2.score_query(q)
    rank2 = sorted(range(len(p.paths)), key=lambda i: (-s2[i], i))

    idx = {x: i for i, x in enumerate(p.paths)}
    sym = [0.0] * len(p.paths)
    for path, ul in p.units_by_path.items():
        i = idx.get(path)
        if i is None:
            continue
        for u in ul:
            toks = set(P0.tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            sym[i] += len(toks & qset)
    rank3 = sorted(range(len(p.paths)), key=lambda i: (-sym[i], i))

    prf = list(q)
    extra = Counter()
    for i in rank1[:5]:
        for t, c in p.counters[i].items():
            if t in qset or t not in bm1.idf:
                continue
            extra[t] += bm1.idf[t] * c
    prf.extend(t for t, _ in extra.most_common(10))
    s4 = bm1.score_query(prf)
    rank4 = sorted(range(len(p.paths)), key=lambda i: (-s4[i], i))

    out = {}
    for name, order in (("content", rank1), ("path", rank2), ("symbol", rank3), ("prf", rank4)):
        out[name] = {p.paths[i]: r for r, i in enumerate(order, 1)}
    return out


def main():
    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)

    buckets = Counter()
    rows = []
    missing_detail = []
    t0 = 0
    import time
    st = time.time()

    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            p0 = w._p0

            gf = list(gold[iid]["gold_files"])
            in_paths = [x for x in gf if x in p0.s0_rank_of]
            miss = [x for x in gf if x not in p0.s0_rank_of]

            if miss:
                buckets["gold 文件不在索引"] += 1
                missing_detail.append({"iid": iid, "missing": miss[:3],
                                       "n_paths": len(p0.paths)})

            best = min((p0.s0_rank_of[x] for x in in_paths), default=None)
            if best is not None:
                if best <= WINDOW:
                    buckets["窗口内(<=15)"] += 1
                elif best <= 30:
                    buckets["16-30"] += 1
                elif best <= 100:
                    buckets["31-100"] += 1
                elif best <= 300:
                    buckets["101-300"] += 1
                else:
                    buckets[">300"] += 1

            if best is None or best > WINDOW:
                # 窗口外：收集归因所需的一切
                rms = rank_maps(p0)
                if in_paths:
                    gpath = min(in_paths, key=lambda x: p0.s0_rank_of[x])
                    per_route = {k: rms[k].get(gpath) for k in rms}
                    # 信号层：issue 词项在 gold 文件 vs top1 文件里的覆盖
                    gi = p0.paths.index(gpath)
                    gcov = len(set(p0.counters[gi]) & set(terms)) / max(1, len(set(terms)))
                    ti = 0
                    tcov = len(set(p0.counters[ti]) & set(terms)) / max(1, len(set(terms)))
                    # gold 文件大小
                    gtok = p0.lengths[gi]
                    ttok = p0.lengths[ti]
                    rows.append({
                        "iid": iid, "s0_rank": best, "n_goldfiles": len(gf),
                        "per_route": per_route, "gcov": gcov, "tcov": tcov,
                        "gtok": gtok, "ttok": ttok,
                        "top1": p0.paths[ti],
                    })
        except Exception as e:
            buckets["异常"] += 1
        finally:
            if w is not None:
                w.close()
            del w
            import gc; gc.clear if False else gc.collect()

        if n % 25 == 0:
            print("  %3d/%d  Pool._cache=%d  %.0fs" % (
                n, len(iids), len(P0.Pool._cache), time.time() - st), flush=True)

    print()
    print("=== L0/L1 分箱（%d 题，窗口 = 前 %d 个文件）===" % (len(iids), WINDOW))
    tot = sum(buckets.values())
    for k in ["窗口内(<=15)", "16-30", "31-100", "101-300", ">300",
              "gold 文件不在索引", "异常"]:
        v = buckets.get(k, 0)
        print("  %-22s %4d  %5.1f%%" % (k, v, 100 * v / max(1, tot)))

    print()
    print("=== gold 文件不在索引的明细（前 8 条）===")
    for d in missing_detail[:8]:
        print("  ", json.dumps(d, ensure_ascii=False))

    print()
    print("=== L2 分路归因（窗口外的 %d 题）===" % len(rows))
    if rows:
        for route in ("content", "path", "symbol", "prf"):
            vals = [r["per_route"].get(route) for r in rows if r["per_route"].get(route)]
            if not vals:
                print("  %-8s 全部未命中索引" % route)
                continue
            vals.sort()
            print("  %-8s gold 名次 中位 %5d  均值 %7.0f  最好 %4d  最差 %5d  在 top15 内 %d/%d" % (
                route, vals[len(vals)//2], sum(vals)/len(vals), vals[0], vals[-1],
                sum(1 for v in vals if v <= WINDOW), len(rows)))

        print()
        print("=== L3 信号层：issue 词项覆盖率 ===")
        g = sorted(r["gcov"] for r in rows)
        t = sorted(r["tcov"] for r in rows)
        print("  gold 文件  中位 %.3f  均值 %.3f" % (g[len(g)//2], sum(g)/len(g)))
        print("  top1 文件  中位 %.3f  均值 %.3f" % (t[len(t)//2], sum(t)/len(t)))
        lower = sum(1 for r in rows if r["gcov"] < r["tcov"])
        print("  gold 覆盖低于 top1 的题：%d / %d = %.1f%%" % (lower, len(rows), 100*lower/len(rows)))

        print()
        print("=== gold 文件是否**更小**（短文件 BM25 天然吃亏）===")
        gsz = sorted(r["gtok"] for r in rows)
        tsz = sorted(r["ttok"] for r in rows)
        print("  gold 文件 token  中位 %d" % gsz[len(gsz)//2])
        print("  top1 文件 token  中位 %d" % tsz[len(tsz)//2])

    out = ROOT / "runs/early-probes/009-mechanism-library/20261112T1540-miss-file-diagnosis"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps({
        "tasks": len(iids), "window": WINDOW,
        "buckets": dict(buckets),
        "missing_detail": missing_detail,
        "outside": rows,
    }, ensure_ascii=False), encoding="utf-8")
    print()
    print("-> %s" % out)


main()
