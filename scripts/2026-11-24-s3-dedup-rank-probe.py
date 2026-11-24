"""115 二级诊断：被下沉的函数原本排第几（零模型调用，抽样重算）。

115 全量读数是 base 与 dedup 逐 K 完全相同、逐题 up=down=0。要回答「规则是否碰到过前 10」，
必须知道每个被下沉函数在原序里的名次——`rows.jsonl` 只存了 gold 的名次，没存这个。

本脚本用同一份冻结实现，在抽样题上重算并落每个被下沉函数的名次，只作机制定位，
不改 115 的主读数。

用法：
  python scripts/2026-11-24-s3-dedup-rank-probe.py --sample 40
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
import pool as P0
import p1_access as P1
from curaloc import Repository

spec = importlib.util.spec_from_file_location(
    "d115", ROOT / "scripts/2026-11-24-s3-forwarder-dedup.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

OUT = ROOT / "runs/s3-function-locator/115-evidence-dedup/20261124-rank-probe"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--outdir")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    outdir = Path(args.outdir) if args.outdir else OUT
    outdir.mkdir(parents=True, exist_ok=True)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in D.SOURCE.open(encoding="utf-8") if l.strip()}
    # 只取 115 里至少触发过一次分组的题
    fired = [json.loads(l)["iid"]
             for l in (D.OUT_DEFAULT / "rows.jsonl").open(encoding="utf-8")
             if l.strip() and json.loads(l)["stats"]["demoted"] > 0]
    iids = sorted(fired)[: args.sample]
    print(f"probe {len(iids)} fired tasks", flush=True)

    started = time.monotonic()
    rows = []
    with P0.sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                snapshot = w.snapshot_id
                base = D.order_global(allf, files)
                repo = Repository(conn, snapshot, *D.identity(conn, snapshot))
                nodes = D.symbol_nodes(repo, files)
                _, stats = D.dedup(base, nodes)
                pos = {(f["path"], f["qname"]): i + 1 for i, f in enumerate(base)}
                rec = {"iid": iid, "candidates": len(base), "groups": []}
                for g in stats["groups_fired"]:
                    members = [(m[0], m[1], pos.get((m[0], m[1]))) for m in g["members"]]
                    rec["groups"].append({
                        "key": g["key"], "args": g["args"],
                        "members": [{"path": m[0], "qname": m[1], "rank": m[2]}
                                    for m in members],
                    })
                rows.append(rec)
            except Exception as exc:  # noqa: BLE001
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if repo is not None:
                    del repo
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)
            if n % 10 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} rss={memguard.rss_mb():.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)

    (outdir / "rank_probe.jsonl").write_bytes(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8"))

    ranks, in10, in20 = [], 0, 0
    for r in rows:
        for g in r["groups"]:
            for m in g["members"][1:]:          # members[0] 是保留项
                if m["rank"] is not None:
                    ranks.append(m["rank"])
                    in10 += m["rank"] <= 10
                    in20 += m["rank"] <= 20
    ranks.sort()
    print(f"\nprobed tasks {len(rows)}, demoted functions {len(ranks)}")
    if ranks:
        print(f"  rank min {ranks[0]}  median {ranks[len(ranks)//2]}  max {ranks[-1]}")
        print(f"  demoted inside top-10: {in10}")
        print(f"  demoted inside top-20: {in20}")
        print(f"  demoted inside top-100: {sum(1 for x in ranks if x <= 100)}")
    print(f"\nwrote {outdir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
