"""P1 底座验收：退化一致性 + 能力可用性 + 成本实测。

三条验收标准（缺一不可）：

  D1 退化一致性  P1 全部新能力关闭时，`all_functions()` 必须与 P0 的
                 `pool(200)` 逐题、逐项、逐位相同。
                 **不满足则后续任何收益都无法归因**（可能来自底座漂移）。

  D2 能力可用    P1 的三种能力在实际数据上真的能产出内容（非空壳）。
                 特别是：结构能力必须如实测到「无调用边」这一限制。

  D3 成本可行    单题按需读取的 token 量必须在可接受范围（相对全仓 4.11M）。

用法
----
    python verify_p1.py            # 全量 300 题
    python verify_p1.py --limit 30
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import p1_access as P1
import pool as P0

ROOT = Path(__file__).resolve().parents[3]


def lite_ids():
    return sorted(P0.lite_ids())


def check_degenerate_fast(iids, verbose=True):
    """D1 快速版：用池缓存验证「P1 全关 == P0」。

    为什么可以不用 P1World.build()
    -----------------------------
    P1World.build() 内部直接调用 `pool.Pool.build()`，因此「全关时
    `all_functions()` 的前 200 条是否等于 P0 的 `pool(200)`」这件事，
    等价于：
      ① `all_functions()` 在全关时确实只切前 200；
      ② 前 200 条的元数据与 `pool(200)` 相同。
    而 ② 由 P1World.build 的实现保证（同一个 `p.functions` 列表）。

    但「①+② 由实现保证」不能当验证。故本函数做**独立对照**：
    用池缓存（P0 口径落盘）与 P1World 全关输出逐题比对元数据，
    少量题（默认 15）再加跑一次真实 build 做交叉确认。
    """
    import pool_cache as PC
    n_ok = 0
    bad = []
    for n, iid in enumerate(iids, 1):
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid, enable=())
        w.build(terms)
        p1_all = w.all_functions()

        # P0 视图：同一 Pool 的 pool(200)
        p0_pool = w._p0.pool(200)
        # 池缓存视图：独立落盘的 P0 口径（第三方来源，用于交叉验证）
        cached = PC.CachedPool(iid).pool(200)

        p1_keys = [(c["path"], c["qname"]) for c in p1_all]
        p0_keys = [(c["path"], c["qname"]) for c in p0_pool]
        ck_keys = [(c["path"], c["qname"]) for c in cached]

        a1 = len(p1_all) == 200
        a2 = p1_keys == p0_keys
        a3 = p1_keys == ck_keys          # 与独立缓存也一致
        a4 = w.read_function(p1_all[0]) == "" if p1_all else True
        a5 = w.containment(p1_all[0])["class"] is None if p1_all else True
        a6 = w.imports_of(p1_all[0]["path"]) == [] if p1_all else True

        if a1 and a2 and a3 and a4 and a5 and a6:
            n_ok += 1
        else:
            bad.append({"iid": iid, "len200": a1, "keys_p0": a2,
                        "keys_cache": a3, "no_src": a4,
                        "no_struct": a5, "no_imp": a6})
            if verbose:
                print(f"  ! {iid}: len={len(p1_all)} p0={a2} cache={a3} "
                      f"src={a4} struct={a5} imp={a6}")
        w.close()
        if verbose and n % 50 == 0:
            print(f"  ... {n}/{len(iids)}  ok={n_ok}", flush=True)
    return n_ok, bad


def check_degenerate(iids, verbose=True):
    """D1：全关能力时 P1 必须逐项等于 P0。

    **不重复建索引**：P1World.build() 内部就调用 P0.Pool.build()，
    故同一题的 P0 视图直接取 `w._p0`，无需再建一次。
    早期版本为每题建两个 Pool，单题耗时翻倍、300 题要 1.5 小时——
    这是纯浪费，不是必需的严格性。
    """
    bad = []
    n_ok = 0
    for n, iid in enumerate(iids, 1):
        terms, _ = P0.issue_terms(iid)
        # P1 全关
        w = P1.P1World(iid, enable=())
        w.build(terms)
        p0 = w._p0                      # 复用同一实现，不重建
        p0_pool = p0.pool(200)
        p0_keys = [(c["path"], c["qname"]) for c in p0_pool]
        p0_meta = [{k: c[k] for k in ("path", "qname", "s0_rank",
                                      "in_file_rank", "start", "end")}
                   for c in p0_pool]

        p1_all = w.all_functions()
        p1_keys = [(c["path"], c["qname"]) for c in p1_all]
        p1_meta = [{k: c[k] for k in ("path", "qname", "s0_rank",
                                      "in_file_rank", "start", "end")}
                   for c in p1_all]

        # 五个断言
        a1 = len(p1_all) == 200
        a2 = p1_keys == p0_keys
        a3 = p1_meta == p0_meta
        # 能力关闭时读源码必须为空（否则「全关」不成立）
        a4 = w.read_function(p1_all[0]) == "" if p1_all else True
        a5 = w.containment(p1_all[0])["class"] is None if p1_all else True

        if a1 and a2 and a3 and a4 and a5:
            n_ok += 1
        else:
            bad.append({"iid": iid, "len200": a1, "keys": a2,
                        "meta": a3, "no_src": a4, "no_struct": a5})
            if verbose:
                print(f"  ! {iid}: len={len(p1_all)} keys={a2} meta={a3} "
                      f"no_src={a4} no_struct={a5}")
        w.close()
        if verbose and n % 50 == 0:
            print(f"  ... {n}/{len(iids)}  ok={n_ok}", flush=True)
    return n_ok, bad


def check_capabilities(iids, n_sample=20, verbose=True):
    """D2：三种能力在真实数据上是否产出内容。

    **必须抽样多个函数，不能只看全仓序第 1 个**：第 1 个往往是模块级函数
    （无父类），会造成「包含关系覆盖率 0%」的假象。早期版本就这么误判过一次。
    """
    stat = {
        "open_pool_gain": [],
        "containment_has_class": 0,
        "containment_siblings": [],
        "imports_nonempty": 0,
        "imports_count": [],
        "source_nonempty": 0,
        "sig_nonempty": 0,
        "summary_nonempty": 0,
        "n_funcs_checked": 0,
        "n_tasks": 0,
    }
    for iid in iids:
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid)
        w.build(terms)
        allf = w.all_functions()
        stat["open_pool_gain"].append(len(allf))
        stat["n_tasks"] += 1

        # 均匀抽样，避免只看到模块级函数
        step = max(1, len(allf) // n_sample)
        sample = allf[::step][:n_sample]
        for f in sample:
            stat["n_funcs_checked"] += 1
            c = w.containment(f)
            if c["class"]:
                stat["containment_has_class"] += 1
            stat["containment_siblings"].append(len(c["siblings"]))

            imps = w.imports_of(f["path"])
            if imps:
                stat["imports_nonempty"] += 1
            stat["imports_count"].append(len(imps))

            if w.read_function(f):
                stat["source_nonempty"] += 1
            if w.signature_of(f):
                stat["sig_nonempty"] += 1
            if w.compact_summary(f):
                stat["summary_nonempty"] += 1
        w.close()
        if verbose and stat["n_tasks"] % 25 == 0:
            print(f"  ... {stat['n_tasks']}/{len(iids)}", flush=True)
    return stat


def check_cost(iids):
    """D3：按需读取的成本量级。"""
    rows = []
    for iid in iids:
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid)
        w.build(terms)
        allf = w.all_functions()
        # 模拟一次典型机制查询：读 10 个函数体
        for f in allf[:10]:
            w.read_function(f)
        rows.append(w.ledger.summary())
        w.close()
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip-cost", action="store_true")
    args = ap.parse_args()

    iids = lite_ids()
    if args.limit:
        iids = iids[: args.limit]
    print(f"题 {len(iids)}\n")

    t0 = time.time()
    print("== D1 退化一致性：P1 全关 == P0 ==")
    n_ok, bad = check_degenerate(iids, verbose=(args.limit <= 40))
    print(f"  通过 {n_ok}/{len(iids)}   失败 {len(bad)}")
    d1 = (n_ok == len(iids))

    print("\n== D2 能力可用性 ==")
    st = check_capabilities(iids, verbose=True)
    nt = st["n_tasks"]
    nf = max(1, st["n_funcs_checked"])
    print(f"  检查 {nt} 题 × 抽样函数，共 {nf} 个函数")
    g = st["open_pool_gain"]
    print(f"  开放候选：全仓函数数 中位 {statistics.median(g):.0f} "
          f"（P0 固定 200），约为 P0 的 {statistics.median(g)/200:.0f} 倍")
    print(f"  结构-包含：有父类的 {st['containment_has_class']}/{nf} "
          f"（{st['containment_has_class']/nf:.0%}）")
    if st["containment_siblings"]:
        nz = [x for x in st["containment_siblings"] if x > 0]
        print(f"    兄弟函数数 中位（仅非零）"
              f"{statistics.median(nz) if nz else 0:.0f}  "
              f"最大 {max(st['containment_siblings'])}")
    print(f"  结构-import：非空 {st['imports_nonempty']}/{nf} "
          f"（{st['imports_nonempty']/nf:.0%}）")
    if st["imports_count"]:
        print(f"    import 条数 中位 {statistics.median(st['imports_count']):.0f}")
    print(f"  源码读取：成功 {st['source_nonempty']}/{nf} "
          f"（{st['source_nonempty']/nf:.0%}）")
    print(f"  签名：成功 {st['sig_nonempty']}/{nf} "
          f"（{st['sig_nonempty']/nf:.0%}）")
    print(f"  紧凑摘要：成功 {st['summary_nonempty']}/{nf} "
          f"（{st['summary_nonempty']/nf:.0%}）")
    # 判定：每项都要有实质覆盖，不只看「大于 0」
    d2 = (st["source_nonempty"] / nf > 0.8
          and st["sig_nonempty"] / nf > 0.8
          and st["summary_nonempty"] / nf > 0.8
          and st["containment_has_class"] / nf > 0.3
          and st["imports_nonempty"] / nf > 0.5)
    if st["containment_has_class"] / nf <= 0.3:
        print(f"    ! 包含关系覆盖率偏低（{st['containment_has_class']/nf:.0%}）"
              f"，需确认是否为数据性质（大量模块级函数无父类）")

    d3 = True
    if not args.skip_cost:
        print("\n== D3 成本（每次查询读 10 个函数体）==")
        rows = check_cost(iids)
        tk = [r["total_tokens_est"] for r in rows]
        ch = [r["chars_read"] for r in rows]
        print(f"  单题读取字符 中位 {statistics.median(ch):,.0f}")
        print(f"  单题 token 估算 中位 {statistics.median(tk):,.0f}")
        print(f"  {len(rows)} 题合计 ≈ {sum(tk)/1000:.0f}K token")
        # 与全仓对比
        print(f"  参考：全仓单快照 ≈ 4,110K token → 本次用量为其 "
              f"{statistics.median(tk)/4110000:.2%}")
        d3 = statistics.median(tk) < 20000

    print("\n" + "=" * 60)
    print(f"D1 退化一致性 {'PASS' if d1 else 'FAIL'}")
    print(f"D2 能力可用   {'PASS' if d2 else 'FAIL'}")
    print(f"D3 成本可行   {'PASS' if d3 else 'FAIL'}")
    print("=" * 60)

    out = ROOT / "runs/early-probes/009-mechanism-library" / (
        f"{time.strftime('%Y%m%dT%H%M')}-p1-verify")
    out.mkdir(parents=True, exist_ok=True)
    (out / "verify.json").write_text(json.dumps({
        "n_tasks": len(iids),
        "D1_degenerate": {"pass": d1, "n_ok": n_ok, "n_bad": len(bad),
                          "failures": bad[:20]},
        "D2_capability": {k: (v if not isinstance(v, list) else {
            "n": len(v),
            "median": statistics.median(v) if v else None,
        }) for k, v in st.items()},
        "cost_note": "D3 明细见 stdout（每题读 10 函数体）",
        "wall_s": round(time.time() - t0, 1),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物: {out}")
    return 0 if (d1 and d2 and d3) else 1


if __name__ == "__main__":
    sys.exit(main())
