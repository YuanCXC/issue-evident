"""046 配套：准入网格的统计判读 + 六层归因的正式重算。

## 为什么必须有这个脚本

046 的组 A 产出的是「网格上每个格子的 gold 数与符号数」。
格子有几十个，**只报最高分等于在全网格上挑选噪声**。
故本脚本做两件事：

1. **配对检验**：对每个格子里逐 gold 的命中向量，与 `current|F10|T3` 做
   McNemar 精确检验（`p = 2·Σ_{i≤min(b,c)} C(n,i)/2^n`）。
   只有 `p < 0.05` 且 `c > b` 的格子才算「准入规则变体真的更好」。
2. **符号成本**：每个格子的 `n` 与 `current` 的比值。准入池越大，
   S4 的胶囊提示越长、S5 的候选越多——不是免费扩张。

## 为什么不用 030 的 stage 而用 027 的流水**

030 的 `L1/L2/L4` 是三分类，把「S5 读序」与「S6 装包」混成一层。
本轮要判的正是这两层的去留，必须分开。故用 027 落盘的
`admitted_keys` / `ordered_keys` / 012 的 `shown_symbols` / `functions` 重建六层。

六层定义（逐 gold）：

    L6_hit                    进了最终前 10
    L5_shown_rank_miss        展示了，但没排进前 10
    L4_packing_cut            在读序里，但被 S6 装包截断
    L3_admitted_not_shown     在准入池里，但没进读序
    L2_file_not_admitted      文件在窗口里，但符号没被准入
    L1_file_outside_window    gold 文件根本不在前 F 个文件

用法：
    py -3.12 experiments/046-curaloc-later-stage-audit/analyse.py \
        --run-id 20261118-laterstage300
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
FUNNEL = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
F, T = 10, 3
BASELINE = "current|F10|T3"


def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def mcnemar_exact(b, c):
    """双侧 McNemar 精确检验。b/c 是两个方向的不一致对数。"""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def fmt_p(p):
    return "<0.0001" if p < 0.0001 else f"{p:.4f}"


def blame_chain():
    """六层归因（逐 gold 与逐题两个口径）。返回 (per_gold, per_task, nonempty)。"""
    d027 = {r["iid"]: r for r in rows(FUNNEL / "rows.jsonl")}
    d012 = {r["iid"]: r for r in rows(SOURCE / "rows.jsonl") if r.get("outcome") == "ok"}

    per_gold = Counter()
    per_task = Counter()
    file_window = Counter()
    for iid, rec in d027.items():
        gold = set(map(tuple, rec["gold"]))
        if not gold:
            continue
        base = d012[iid]
        n_shown = base["shown_symbols"]
        ordered = list(map(tuple, rec["ordered_keys"]))
        shown = set(ordered[:n_shown])
        ordered_all = set(ordered)
        pool = set(map(tuple, rec["admitted_keys"]))
        final = set(map(tuple, base["functions"]))
        window = set(base["scoped_files"][:F])

        for key in gold:
            path = key[0]
            if key in final:
                stage = "L6_hit"
            elif key in shown:
                stage = "L5_shown_rank_miss"
            elif key in ordered_all:
                stage = "L4_packing_cut"
            elif key in pool:
                stage = "L3_admitted_not_shown"
            elif path in window:
                stage = "L2_file_not_admitted"
            else:
                stage = "L1_file_outside_window"
            per_gold[stage] += 1

        for name, cond in (("all_in_final", gold <= final),
                           ("all_shown", gold <= shown),
                           ("all_ordered", gold <= ordered_all),
                           ("all_in_pool", gold <= pool),
                           ("all_file_in_window", {g[0] for g in gold} <= window)):
            per_task[name] += bool(cond)
        file_window["nonempty"] += 1

    return per_gold, per_task, file_window["nonempty"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    out = ROOT / "runs/curaloc-base/046-curaloc-later-stage-audit" / args.run_id
    records = [r for r in rows(out / "rows.jsonl")]
    print(f"tasks {len(records)}  gold {sum(len(r['gold']) for r in records)}")

    # ---------------- 组 A：准入网格 + 逐 gold McNemar
    records_with_gold = [r for r in records if r["gold"]]
    bits = {}
    for r in records_with_gold:
        for key, value in r["admit_grid"].items():
            bits.setdefault(key, []).append(value["bits"])
    bits = {k: "".join(v) for k, v in bits.items()}
    sizes = {}
    for r in records_with_gold:
        for key, value in r["admit_grid"].items():
            sizes[key] = sizes.get(key, 0) + value["n"]
    total_gold = sum(len(r["gold"]) for r in records_with_gold)
    assert all(len(v) == total_gold for v in bits.values()), \
        f"位串长度不齐：{ {k: len(v) for k, v in bits.items()} } 应全为 {total_gold}"
    assert BASELINE in bits, f"缺少基线格子 {BASELINE}"

    print()
    print("=== 组 A：准入网格（逐 gold 位串，配对 McNemar vs 基线）===")
    base_bits = bits[BASELINE]
    table = []
    for key, value in bits.items():
        gold = value.count("1")
        b = sum(1 for x, y in zip(base_bits, value) if x == "1" and y == "0")
        c = sum(1 for x, y in zip(base_bits, value) if x == "0" and y == "1")
        table.append({"key": key, "gold": gold, "n": sizes[key], "b": b, "c": c,
                      "p": mcnemar_exact(b, c)})
    table.sort(key=lambda d: (-d["gold"], d["n"]))
    print(f"  基线 {BASELINE}：gold {base_bits.count('1')}  "
          f"符号 {sizes[BASELINE]}")
    print(f"  {'格子':28s}{'gold':>6s}{'Δ':>6s}{'符号数':>10s}{'Δ%':>8s}"
          f"{'胜':>5s}{'负':>5s}{'p':>10s}{'判定':>10s}")
    for d in table[:18]:
        verdict = "更好" if (d["p"] < 0.05 and d["c"] > d["b"]) else (
            "更差" if (d["p"] < 0.05 and d["c"] < d["b"]) else "不显著")
        print(f"  {d['key']:28s}{d['gold']:>6d}{d['gold'] - base_bits.count('1'):>+6d}"
              f"{d['n']:>10d}{(d['n'] / sizes[BASELINE] - 1) * 100:>+7.1f}%"
              f"{d['c']:>5d}{d['b']:>5d}{fmt_p(d['p']):>10s}{verdict:>10s}")

    # 天花板：all_top_f 与现状的差
    ceiling = max((d["gold"] for d in table if d["key"].startswith("all_top_f")), default=None)
    print()
    print(f"  天花板（前 F 个文件全部符号准入）：{ceiling}  "
          f"相对现状 {base_bits.count('1')} 差 {ceiling - base_bits.count('1'):+d}")

    # ---------------- 组 B：四种读序
    print()
    print("=== 组 B：同预算四种读序 ===")
    ks = records[0]["orders"]["poll"]
    ks = [k for k in ks if k.startswith("gold@")]
    ks.sort(key=lambda s: int(s.split("@")[1]))
    print(f"  {'臂':>14s}" + "".join(f"{k.split('@')[1]:>8s}" for k in ks)
          + f"{'全序':>8s}{'长度':>10s}")
    for arm in ("poll", "sequential", "starts_only", "pool_order"):
        vals = {k: sum(r["orders"][arm][k] for r in records) for k in ks}
        allg = sum(r["orders"][arm]["gold_all"] for r in records)
        n = sum(r["orders"][arm]["n"] for r in records)
        print(f"  {arm:>14s}" + "".join(f"{vals[k]:>8d}" for k in ks)
              + f"{allg:>8d}{n:>10d}")

    # 逐题配对必须**等块预算**：每条臂都只读前 K 块，故 gold@K 是同一成本下的对照。
    # 不能拿「全序」比：poll 全序 4,891 块，pool_order 全序 115,920 块，成本差 23 倍。
    print()
    print("  等块预算配对（每题 gold@K，vs poll；McNemar 逐题方向）：")
    print(f"    {'臂':>14s}{'K':>5s}{'该臂':>7s}{'poll':>7s}{'净':>6s}{'p':>10s}")
    per_k = {}
    for arm in ("sequential", "starts_only", "pool_order"):
        for k in ks:
            b = c = 0
            tot_alt = tot_cur = 0
            for r in records:
                cur = r["orders"]["poll"][k]
                alt = r["orders"][arm][k]
                tot_alt += alt
                tot_cur += cur
                if alt > cur:
                    c += 1
                elif alt < cur:
                    b += 1
            p = mcnemar_exact(b, c)
            per_k[f"{arm}|{k}"] = {"alt": tot_alt, "poll": tot_cur,
                                   "b": b, "c": c, "p": p}
            print(f"    {arm:>14s}{k.split('@')[1]:>5s}{tot_alt:>7d}{tot_cur:>7d}"
                  f"{tot_alt - tot_cur:>+6d}{fmt_p(p):>10s}")

    # 交叉点：pool_order 从哪一档开始超过 poll
    print()
    print("  两条序的形状（这是关键，不是谁更强）：")
    for k in ks:
        print(f"    K={k.split('@')[1]:>4s}  poll {records and sum(r['orders']['poll'][k] for r in records):>4d}"
              f"   pool_order {sum(r['orders']['pool_order'][k] for r in records):>4d}")

    # ---------------- 组 C
    print()
    print("=== 组 C：动作与窗口 ===")
    counts = Counter()
    contrib = Counter()
    for r in records:
        counts.update(r["actions"]["counts"])
        contrib.update(r["actions"]["gold_contribution"])
    print(f"  starts 动作分布 {dict(counts)}")
    print(f"  gold 到达来源  {dict(contrib)}")
    gs = sum(r["gold_symbols"] for r in records)
    tr = sum(r["gold_truncated_60"] for r in records)
    print(f"  gold 符号 {gs}，被 60 行切掉 {tr}（{tr / max(1, gs) * 100:.1f}%）")

    # ---------------- 六层归因
    print()
    print("=== 六层归因（逐 gold，合计应为 372）===")
    per_gold, per_task, nonempty = blame_chain()
    order = ("L6_hit", "L5_shown_rank_miss", "L4_packing_cut",
             "L3_admitted_not_shown", "L2_file_not_admitted", "L1_file_outside_window")
    for name in order:
        print(f"  {name:26s}{per_gold[name]:>6d}")
    print(f"  {'合计':26s}{sum(per_gold.values()):>6d}")
    print()
    print("=== 六层归因（逐题，全部 gold 都在本层内）===")
    for name in ("all_file_in_window", "all_in_pool", "all_ordered", "all_shown", "all_in_final"):
        print(f"  {name:22s}{per_task[name]:>6d} / {nonempty}")

    result = {
        "run_id": args.run_id,
        "tasks": len(records),
        "gold": sum(len(r["gold"]) for r in records),
        "admit_grid": {d["key"]: {"gold": d["gold"], "n": d["n"],
                                  "vs_baseline_b": d["b"], "vs_baseline_c": d["c"],
                                  "p": d["p"]} for d in table},
        "ceiling_gain": ceiling - base_bits.count("1"),
        "orders": {arm: {k: sum(r["orders"][arm][k] for r in records) for k in ks}
                   | {"gold_all": sum(r["orders"][arm]["gold_all"] for r in records),
                      "n": sum(r["orders"][arm]["n"] for r in records)}
                   for arm in ("poll", "sequential", "starts_only", "pool_order")},
        "actions": {"counts": dict(counts), "gold_contribution": dict(contrib),
                    "gold_symbols": gs, "gold_truncated_60": tr},
        "orders_equal_budget": per_k,
        "blame_gold": dict(per_gold),
        "blame_task": dict(per_task),
        "nonempty_tasks": nonempty,
    }
    target = out / "analysis.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print()
    print(f"已写 {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
