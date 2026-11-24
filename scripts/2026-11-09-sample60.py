"""60 题分层子集的**确定性**抽样（预注册口径）。

为什么要单独一个脚本：60 题是主实验的最小样本量（见
`docs/design/2026-11-09-约束证据动作闭环预注册协议.md` §5）。若抽样规则留在
对话里，事后无法复核；若换 seed 不报，就等于可以反复挑样本。

规则（预注册，运行前冻结）：
  1. 分层键 = repo 名（iid 前缀），共 12 个 repo。
  2. 每个 repo **至少 3 题**（不足 3 题的 repo 全取）。
  3. 剩余名额按各 repo 的可用题数**比例**分配，用最大余数法取整。
  4. repo 内用固定 seed 的 `random.Random.sample` 抽取，**抽完后排序输出**。

seed 写死在 `SEED`，改动必须在预注册协议的「判据变更记录」登记。

为什么不是等比例 60（django 22.8 题）：django/sympy 两库合计占 63.7%，
纯等比例会让 10 个 repo 各只有 1–2 题，**分层失去意义**。故取「保底 + 比例」
折中，代价是 django 被低估——报告里必须写明这一点。

用法
----
    python scripts/2026-11-09-sample60.py            # 打印并写入 runs/
    python scripts/2026-11-09-sample60.py --dry-run  # 只打印
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E          # noqa: E402
import pool as P0             # noqa: E402

SEED = 20261109
N_TARGET = 60
MIN_PER_REPO = 3


def allocate(by_repo):
    repos = sorted(by_repo)
    base = {r: min(MIN_PER_REPO, len(by_repo[r])) for r in repos}
    remain = N_TARGET - sum(base.values())
    if remain < 0:
        raise ValueError(f"repo 数 {len(repos)} × {MIN_PER_REPO} 超过目标 {N_TARGET}")
    weight = {r: len(by_repo[r]) for r in repos}
    tot = sum(weight.values())
    frac = {r: remain * weight[r] / tot for r in repos}
    floor = {r: int(frac[r]) for r in repos}
    left = remain - sum(floor.values())
    # 最大余数法；余数相同按 repo 名排序，保证确定性
    order = sorted(repos, key=lambda r: (-(frac[r] - floor[r]), r))
    for r in order[:left]:
        floor[r] += 1
    return {r: base[r] + floor[r] for r in repos}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    by_repo = collections.defaultdict(list)
    for iid in sorted(gold):
        by_repo[iid.split("__")[0]].append(iid)

    alloc = allocate(by_repo)
    rng = random.Random(SEED)
    picked = []
    for r in sorted(by_repo):
        picked.extend(rng.sample(sorted(by_repo[r]), alloc[r]))
    picked = sorted(picked)

    print(f"seed={SEED}  n_target={N_TARGET}  min_per_repo={MIN_PER_REPO}")
    print(f"{'repo':<15s} {'avail':>6s} {'alloc':>6s} {'share':>7s} "
          f"{'avail_share':>11s}")
    for r in sorted(by_repo):
        print(f"{r:<15s} {len(by_repo[r]):6d} {alloc[r]:6d} "
              f"{alloc[r]/N_TARGET:7.1%} {len(by_repo[r])/len(gold):11.1%}")
    print(f"{'TOTAL':<15s} {len(gold):6d} {len(picked):6d}")
    print()
    print("被抽中的 60 题：")
    for i in picked:
        print("  " + i)

    if args.dry_run:
        return 0
    outdir = ROOT / "runs/early-probes/009-mechanism-library/20261109T2110-sample60"
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "sample.json").write_text(json.dumps({
        "seed": SEED, "n_target": N_TARGET, "min_per_repo": MIN_PER_REPO,
        "rule": "每 repo 保底 3 题（不足全取），剩余按可用题数比例、最大余数法取整，"
                "repo 内 random.Random(SEED).sample",
        "alloc": alloc,
        "n_avail": {r: len(v) for r, v in by_repo.items()},
        "iids": picked,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n产物: {outdir / 'sample.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
