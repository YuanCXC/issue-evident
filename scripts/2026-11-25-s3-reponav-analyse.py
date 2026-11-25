"""122 分层归因：目标函数是「进了返回的证据」还是「看过后进了前 10」。

用户 2026-11-25 要求：同步记录哪些目标函数进入过实际返回的证据、哪些最终进了前 10，
以及新增和挤出各多少。这样既能判断结果是否提升，也能看出变化发生在**找到函数**还是
**看过后选中函数**。

读 `runs/s3-function-locator/122-reponav-navigation/<时间戳>/rows.jsonl`，逐题逐臂输出
四个格：

  R∩H  进了返回的源码证据，也进了前 10
  R\\H  进了返回的源码证据，没进前 10（看过但没选中）
  H\\R  进了前 10 但没被查阅（靠符号名直接选中）
  ¬R¬H 既没查阅也没进前 10

并给出两臂之间的「新增 / 挤出 / 只在 A / 只在 B」，按上面四格分解。

用法：
  python scripts/2026-11-25-s3-reponav-analyse.py
  python scripts/2026-11-25-s3-reponav-analyse.py --run runs/s3-function-locator/122-reponav-navigation/20261125-arms
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "runs/s3-function-locator/122-reponav-navigation/20261125-arms"
KS = (6, 8, 10)

sys_path = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]
import sys  # noqa: E402

sys.path[:0] = sys_path


def gold_map():
    spec = importlib.util.spec_from_file_location(
        "eval122a", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
    e = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(e)
    spec2 = importlib.util.spec_from_file_location(
        "pool122a", ROOT / "experiments/009-mechanism-library/code/pool.py")
    p = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(p)
    g = e.load_gold(p.lite_ids())
    return {iid: {tuple(t) for t in (v.get("targets") or [])} for iid, v in g.items()}


def exact_p(a, b):
    n = a + b
    if n == 0:
        return 1.0
    lo = min(a, b)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def bootstrap(deltas, draws=2000, seed=20261125):
    """逐题差值重采样 95% 区间（题为单位，2,000 次，固定种子）。"""
    import random
    rng = random.Random(seed)
    n = len(deltas)
    if n == 0:
        return [0, 0]
    means = []
    for _ in range(draws):
        means.append(sum(deltas[rng.randrange(n)] for _ in range(n)))
    means.sort()
    return [means[int(0.025 * draws)], means[int(0.975 * draws) - 1]]


def load(path):
    return [json.loads(l) for l in path.open(encoding="utf-8") if l.strip()]


def cells(arm_row, k):
    read = {tuple(x) for x in arm_row["read_gold"]}
    top = {tuple(x) for x in arm_row["rank"][:k]}
    return read, top


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", default=str(DEFAULT))
    args = ap.parse_args()
    run = Path(args.run).resolve()
    rows = load(run / "rows.jsonl")
    if not rows:
        print("no rows")
        return
    arms = tuple(rows[0]["arms"].keys())
    try:
        label = str(run.relative_to(ROOT))
    except ValueError:
        label = str(run)
    gold = gold_map()
    out = {"run": label, "tasks": len(rows),
           "gold": sum(len(gold.get(r["iid"], ())) for r in rows),
           "arms": list(arms), "layers": {}, "paired": {}}

    # ---- 分层：只看有 gold 的题
    for arm in arms:
        layer = {k: {"R_H": 0, "R_only": 0, "H_only": 0, "neither": 0} for k in KS}
        tasks = {k: 0 for k in KS}
        read_total = 0
        for r in rows:
            g = gold.get(r["iid"], set())
            if not g:
                continue
            a = r["arms"][arm]
            read = {tuple(x) for x in a["reads"]} & g
            read_total += len(read)
            for k in KS:
                top = {tuple(x) for x in a["rank"][:k]} & g
                layer[k]["R_H"] += len(read & top)
                layer[k]["R_only"] += len(read - top)
                layer[k]["H_only"] += len(top - read)
                layer[k]["neither"] += len(g - (read | top))
                tasks[k] += int(bool(top))
        out["layers"][arm] = {"per_k": {str(k): layer[k] for k in KS},
                              "read_targets": read_total,
                              "tasks_with_hit": {str(k): tasks[k] for k in KS}}

    # ---- 两臂配对：新增 / 挤出 / 共同，并按「是否被查阅」分解
    if len(arms) == 2:
        a_arm, b_arm = arms
        pair = {k: {"A_only": 0, "B_only": 0, "both": 0,
                    "B_only_read_in_B": 0, "A_only_read_in_A": 0,
                    "up": 0, "down": 0, "same": 0, "delta": 0} for k in KS}
        deltas = {k: [] for k in KS}
        changed = []
        for r in rows:
            g = gold.get(r["iid"], set())
            if not g:
                continue
            A, B = r["arms"][a_arm], r["arms"][b_arm]
            readA = {tuple(x) for x in A["reads"]} & g
            readB = {tuple(x) for x in B["reads"]} & g
            for k in KS:
                topA = {tuple(x) for x in A["rank"][:k]} & g
                topB = {tuple(x) for x in B["rank"][:k]} & g
                pair[k]["A_only"] += len(topA - topB)
                pair[k]["B_only"] += len(topB - topA)
                pair[k]["both"] += len(topA & topB)
                pair[k]["B_only_read_in_B"] += len((topB - topA) & readB)
                pair[k]["A_only_read_in_A"] += len((topA - topB) & readA)
                d = len(topB) - len(topA)
                deltas[k].append(d)
                pair[k]["delta"] += d
                pair[k]["up"] += int(d > 0)
                pair[k]["down"] += int(d < 0)
                pair[k]["same"] += int(d == 0)
                if d:
                    changed.append({"iid": r["iid"], "k": k, "delta": d,
                                    "A_only": [list(x) for x in topA - topB],
                                    "B_only": [list(x) for x in topB - topA]})
        for k in KS:
            pair[k]["p"] = round(exact_p(pair[k]["up"], pair[k]["down"]), 6)
            pair[k]["ci95"] = bootstrap(deltas[k])
            pair[k]["tasks_paired"] = len(deltas[k])
        out["paired"] = {f"B_vs_A_K{k}": pair[k] for k in KS}
        out["changed_tasks"] = changed[:60]
    (run / "layers.json").write_bytes(
        (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
