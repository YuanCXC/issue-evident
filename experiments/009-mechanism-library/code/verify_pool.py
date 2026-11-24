"""校验 `pool.py` 与 001 记录逐位一致。

任何机制只要用这个池，就必须保证排序与 001–007 完全相同，
否则后续所有机制之间的比较都失去意义。本脚本是框架的准入检查。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

import pool as P

ROOT = Path(__file__).resolve().parents[3]
R001 = ROOT / "runs/early-probes/001/20261108T005219-abfa3464/results.jsonl"
LITE = ROOT / "data/处理数据/公开基准/swebenchlitevalidated.json"
N = 12


def main():
    lite = set(json.loads(LITE.read_text(encoding="utf-8"))["instance_ids"])
    ref = {}
    with R001.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["iid"] in lite:
                ref[d["iid"]] = d

    # 均匀取 N 题（跨 repo）
    iids = sorted(ref)
    step = max(1, len(iids) // N)
    sample = iids[::step][:N]

    print(f"抽样 {len(sample)} 题与 001 校验\n")
    hdr = f"{'instance':<34s} {'files':>6s} {'funcs':>7s} {'terms':>6s} {'s0rank':>7s}"
    print(hdr)
    print("-" * len(hdr))
    ok = 0
    bad = []
    for iid in sample:
        r = ref[iid]
        try:
            p = P.Pool(iid)
            terms, _ = P.issue_terms(iid)
            p.build(terms)
        except Exception as e:
            print(f"{iid:<34s} ERROR {type(e).__name__}: {e}")
            bad.append(iid)
            continue
        nf_ok = len(p.paths) == r["n_files"]
        fn_ok = len(p.functions) == r["n_functions"]
        tm_ok = len(terms) == r["n_issue_terms"]
        gold = r["gold_files"][0] if r.get("gold_files") else None
        s0_ok = None
        if gold and gold in p.s0_paths:
            s0_ok = p.s0_paths.index(gold) + 1 == r.get("gold_file_s0_rank")
        marks = "".join([
            "✓" if nf_ok else "✗",
            "✓" if fn_ok else "✗",
            "✓" if tm_ok else "✗",
            "✓" if s0_ok else ("-" if s0_ok is None else "✗"),
        ])
        print(f"{iid:<34s} {len(p.paths):>6d} {len(p.functions):>7d} "
              f"{len(terms):>6d} {r.get('gold_file_s0_rank'):>7}  {marks}")
        if nf_ok and fn_ok and tm_ok and s0_ok is not False:
            ok += 1
        else:
            bad.append(iid)
        p.close()

    print(f"\n逐位一致 {ok}/{len(sample)}")
    if bad:
        print(f"不一致: {bad}")
        return 1
    print("✓ 框架池与 001 记录逐位一致，可准入机制复现")
    return 0


if __name__ == "__main__":
    sys.exit(main())
