"""机制能力矩阵：把三条记录汇总成一张可核对的表。

这个脚本**不跑机制**，只读已落盘的运行产物，汇总成矩阵。这样矩阵与原始
数据之间不会出现「重新算一遍得到不同数」的问题。

矩阵的每一行必须同时回答六个问题（否则不足以判断「是不是真互补」）：

| 列 | 回答什么 | 来源 |
|---|---|---|
| 档位 | 该读数在什么信息权限下取得 | `mechanism.STAGE_MAP` |
| 忠实度 | 相对论文丢了多少核心操作 | `mechanism.STAGE_MAP` + 审计清单 |
| 独立改善什么 | 该机制理论上动哪一步 | `STAGE_MAP.why` |
| 新恢复 | 失败→成功的题 | `migrate.py` |
| 引入退化 | 成功→失败的题 | `migrate.py` |
| 资源代价 | 调用/词元/读取行数 | `cost_record` |

**没有迁移数据就不填恢复/退化**——不允许用最终召回反推迁移，那是编造。

用法
----
    python matrix.py                    # 汇总 runs/ 下已有产物
    python matrix.py --md 报告.md        # 同时输出 Markdown 表
"""
from __future__ import annotations

import argparse
import gzip
import importlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "runs/early-probes/009-mechanism-library"
MODULES = ("m0_baseline", "m3_reponav", "m5_rivet")


def _reg():
    import mechanism as M
    for m in MODULES:
        try:
            importlib.import_module(m)
        except ImportError:
            pass
    return M


def find_runs():
    """收集所有单机制运行产物（result.json）。

    **只收 gold 口径与当前一致的产物**。旧产物若用错误口径（S4）算出，
    混进矩阵会让不同口径的数字排在同一张表上——这正是 2026-11-09 之前的
    实际问题，必须由代码拦住，不能靠人记得。
    """
    out, stale = {}, []
    if not RUNS.exists():
        return out, stale
    for d in sorted(RUNS.iterdir()):
        if not d.is_dir():
            continue
        rj = d / "result.json"
        if rj.exists():
            try:
                d_ = json.loads(rj.read_text(encoding="utf-8"))
            except Exception:
                continue
            if d_.get("gold_key") != E.GOLD_KEY:
                stale.append((d.name, d_.get("gold_key")))
                continue
            out.setdefault(d_.get("mech"), []).append((d.name, d_))
    return out, stale


def find_migrate():
    """找最新的 migrate.json。"""
    if not RUNS.exists():
        return None
    cands = sorted([d for d in RUNS.iterdir()
                    if d.is_dir() and (d / "migrate.json").exists()])
    if not cands:
        return None
    d = cands[-1]
    return d.name, json.loads((d / "migrate.json").read_text(encoding="utf-8"))


def find_sweep(mech):
    """找该机制最新的 sweep.json。"""
    if not RUNS.exists():
        return None
    cands = sorted([d for d in RUNS.iterdir()
                    if d.is_dir() and (d / "sweep.json").exists()])
    for d in reversed(cands):
        try:
            s = json.loads((d / "sweep.json").read_text(encoding="utf-8"))
        except Exception:
            continue
        if s.get("mech") == mech:
            return d.name, s
    return None


def reach_stats(mech):
    """从 per_task.jsonl.gz 重算可达性拆分。需要池缓存。"""
    try:
        import pool_cache as PC
    except Exception:
        return None
    runs = (find_runs()[0]).get(mech) or []
    if not runs:
        return None
    d = RUNS / runs[-1][0]
    pt = d / "per_task.jsonl.gz"
    if not pt.exists():
        return None
    per_task = {}
    with gzip.open(pt, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            per_task[r["iid"]] = {
                "recall": r["recall"], "ndcg": r["ndcg"],
                "full": r["full"], "file_mrr": r["file_mrr"],
                "file_hit": r["file_hit"], "hits": r["hits"], "m": r["m"],
                "target": r["target"],
                "recovered": {tuple(x) for x in r["recovered"]},
                "missed": {tuple(x) for x in r["missed"]},
            }
    pool_of = {}
    for iid in per_task:
        try:
            pool_of[iid] = PC.CachedPool(iid).pool(200)
        except KeyError:
            pass
    return E.reach_split(per_task, pool_of)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", default=None)
    args = ap.parse_args()

    M = _reg()
    runs, stale = find_runs()
    mig = find_migrate()

    rows = []
    for mid in sorted(set(list(M.STAGE_MAP) + list(runs))):
        info = M.info_of(mid)
        has_run = mid in runs
        best = None
        if has_run:
            best = max(runs[mid], key=lambda x: (
                (x[1].get("aggregate") or {}).get("recall@10") or 0))
        sw = find_sweep(mid)
        # 单跑产物用默认参数；若存在 sweep，**扫描最优**才是该机制的能力上界。
        # 两者不可混：默认参数下的分数不代表机制上限，误读会低估机制。
        best_sweep = None
        if sw:
            pts = [p for p in (sw[1].get("points") or [])
                   if p.get("recall@10") is not None]
            if pts:
                best_sweep = max(pts, key=lambda p: p.get("recall@10") or 0)
        mm = None
        if mig:
            mm = (mig[1].get("results") or {}).get(mid)
        rows.append({
            "mid": mid,
            "name": info.get("name", ""),
            "paper": info.get("paper", ""),
            "tier": info.get("tier", ""),
            "tier_run": info.get("tier_run"),
            "tier_sufficient": info.get("tier_sufficient"),
            "implemented": info.get("implemented"),
            "fidelity": info.get("fidelity", ""),
            "stage": "+".join(info.get("spans") or []),
            "improves": info.get("why_span", ""),
            "has_run": has_run,
            # 报「扫描最优」，明确标注来源
            "best_recall": (best_sweep.get("recall@10") if best_sweep else
                            ((best[1].get("aggregate") or {}).get("recall@10")
                             if best else None)),
            "best_full": (best_sweep.get("full@10") if best_sweep else
                          ((best[1].get("aggregate") or {}).get("full@10")
                           if best else None)),
            "best_src": ("sweep 最优" if best_sweep else
                         ("默认参数" if best else None)),
            "best_params": (best_sweep.get("params") if best_sweep else
                            (best[1].get("mech_info", {}).get("params")
                             if best else None)),
            "n_sweep_points": len(sw[1].get("points") or []) if sw else 0,
            "n_recovered": mm["n_recovered"] if mm else None,
            "n_degraded": mm["n_degraded"] if mm else None,
            "net": mm["net"] if mm else None,
            "kept": info.get("kept") or [],
            "dropped": info.get("dropped") or [],
        })

    print("=" * 100)
    print("机制能力矩阵（009）")
    if stale:
        print(f"⚠ 已排除 {len(stale)} 个非当前口径的旧产物"
              f"（gold_key≠{E.GOLD_KEY}）:")
        for nm, gk in stale:
            print(f"    {nm}  gold_key={gk}")
    if mig:
        print(f"迁移数据来源: {mig[0]}  基线 {mig[1].get('base')}  "
              f"口径 {mig[1].get('gold_key')}")
    else:
        print("迁移数据: 无（恢复/退化列留空，不得用召回反推）")
    print("=" * 100)
    hdr = (f"{'机制':<4s} {'档位':<4s} {'已跑':<4s} {'充足':<4s} {'忠实度':<6s} "
           f"{'阶段':<8s} {'最优召回':>9s} {'来源':>10s} {'覆盖':>8s} "
           f"{'恢复':>5s} {'退化':>5s} {'净':>5s}")
    print(hdr)
    print("-" * 100)
    for r in rows:
        rec = f"{r['best_recall']:.2%}" if r["best_recall"] is not None else "—"
        fu = f"{r['best_full']:.2%}" if r["best_full"] is not None else "—"
        rc = str(r["n_recovered"]) if r["n_recovered"] is not None else "—"
        dg = str(r["n_degraded"]) if r["n_degraded"] is not None else "—"
        nt = f"{r['net']:+d}" if r["net"] is not None else "—"
        run = r["tier_run"] or "—"
        suf = ("✓" if r["tier_sufficient"] else "✗") if r["tier_sufficient"] is not None else "—"
        src = r["best_src"] or "—"
        print(f"{r['mid']:<4s} {r['tier']:<4s} {run:<4s} {suf:<4s} "
              f"{r['fidelity']:<6s} {r['stage']:<8s} {rec:>9s} {src:>10s} "
              f"{fu:>8s} {rc:>5s} {dg:>5s} {nt:>5s}")

    bad = [r for r in rows if r["tier_sufficient"] is False]
    if bad:
        print("\n⚠ 权限不足：以下机制的读数**不能否证**对应论文机制（只能作该档位下界）")
        for r in bad:
            print(f"    {r['mid']} {r['name']}：声明需 {r['tier']}，"
                  f"实际以 {r['tier_run']} 运行")

    print("\n" + "=" * 100)
    print("可达性拆分（A0 读数必须这样报，否则会被误读为机制能力）")
    print("=" * 100)
    for r in rows:
        if not r["has_run"]:
            continue
        rs = reach_stats(r["mid"])
        if not rs:
            continue
        r["reach"] = rs
        a, u = rs["reachable"], rs["unreachable"]
        print(f"\n{r['mid']} {r['name']}")
        print(f"  全部 n={rs['n_all']}  召回 {a.get('recall@10') or 0:.2%}"
              if False else "", end="")
        print(f"  池内可达 n={rs['n_reachable']}  "
              f"召回 {a.get('recall@10') or 0:.2%}  覆盖 {a.get('full@10') or 0:.2%}")
        print(f"  池内不可达 n={rs['n_unreachable']}（权限所限，机制无过）"
              f"  召回 {u.get('recall@10') or 0:.2%}  "
              f"覆盖 {u.get('full@10') or 0:.2%}")

    out = RUNS / "matrix.json"
    out.write_text(json.dumps({"rows": rows,
                               "migrate_src": mig[0] if mig else None},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物: {out}")

    if args.md:
        lines = ["| 机制 | 论文 | 档位 | 忠实度 | 阶段 | 独立改善什么 | 新恢复 | 引入退化 | 净 | 资源代价 |",
                 "|---|---|---|---|---|---|---:|---:|---:|---|"]
        for r in rows:
            rc = str(r["n_recovered"]) if r["n_recovered"] is not None else "待测"
            dg = str(r["n_degraded"]) if r["n_degraded"] is not None else "待测"
            nt = f"{r['net']:+d}" if r["net"] is not None else "待测"
            lines.append(
                f"| {r['mid']} | {r['paper'] or '—'} | {r['tier']} | "
                f"{r['fidelity']} | {r['stage']} | {r['improves'] or '—'} | "
                f"{rc} | {dg} | {nt} | 见 result.json |")
        Path(args.md).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Markdown: {args.md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
