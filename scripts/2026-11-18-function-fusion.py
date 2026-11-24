"""032 函数层结合的**可严格推导部分**（零新运行）。

## 先说清一处错误（前一版脚本已废）

前一版把 031 的 `top[str(K)]`（**只存命中的 gold**）当成了完整函数序，
再对它取 `[:10]`，于是 `functions_only` 在每个 K 都恒等于 245。
那是「前 10 个命中」而不是「函数序前 10」，读数无效。

**根因**：031 落盘时只保留了 gold 命中与窗口，没有保留函数序的完整名次。
故**真正的融合（interleave / rrf）本轮算不出来**，必须重新跑一份带名次的数据。

本脚本只算三个**严格可推导**的量：

  1. `curaloc@K`    = `ordered_keys[:K]` 的 gold（完整的 CuraLoc 序，可直接截断）
  2. `functions@K`  = 031 落盘的 `top[K]`（原始命中数，不截断）
  3. `union@K`      = 两者并集（**上界**，不可实现，只用来量互补空间）

并报每一段的互补空间，判断融合**值不值得**做。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D027 = ROOT / "runs/curaloc-base/027-curaloc-vs-beta-decompose/20261117-lite300"
D030 = ROOT / "runs/curaloc-base/030-curaloc-gold-funnel/20261117-funnel300"
D031 = ROOT / "runs/s1-file-selection/031-curaloc-sync-retrieval/20261118-sync300"
KS = (10, 20, 50, 100, 200)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main():
    d027 = {r["iid"]: r for r in rows(D027 / "rows.jsonl")}
    d031 = {r["iid"]: r for r in rows(D031 / "rows.jsonl")}
    d030 = {(r["iid"], r["path"], r["name"]): r["stage"] for r in rows(D030 / "rows.jsonl")}
    assert len(d030) == 372, f"030 key 冲突：{len(d030)}"

    iids = sorted(set(d027) & set(d031))
    gold = {iid: {(iid, a, b) for a, b in map(tuple, d027[iid]["gold"])} for iid in iids}
    total = sum(len(v) for v in gold.values())
    print(f"tasks {len(iids)}  gold {total}")

    print("\n=== 三条曲线（单位：372 个 gold 中的命中数）===")
    print(f"  {'K':>5s}{'CuraLoc':>10s}{'函数序':>9s}{'并集':>8s}{'互补':>8s}"
          f"{'函数序独有':>12s}{'CuraLoc 独有':>14s}")
    table = {}
    for k in KS:
        cura = {iid: set((iid, a, b) for a, b in map(tuple, d027[iid]["ordered_keys"][:k]))
                & gold[iid] for iid in iids}
        func = {iid: set((iid, a, b) for a, b in map(tuple, d031[iid]["top"][str(k)]))
                & gold[iid] for iid in iids}
        c = sum(len(v) for v in cura.values())
        f = sum(len(v) for v in func.values())
        u = sum(len(cura[i] | func[i]) for i in iids)
        f_only = sum(len(func[i] - cura[i]) for i in iids)
        c_only = sum(len(cura[i] - func[i]) for i in iids)
        table[k] = {"curaloc": c, "functions": f, "union": u,
                    "functions_only": f_only, "curaloc_only": c_only}
        print(f"  {k:>5d}{c:>10d}{f:>9d}{u:>8d}{u - max(c, f):>8d}"
              f"{f_only:>12d}{c_only:>14d}")

    print("\n=== 判读 ===")
    print("  `互补` = 并集 − 较强的那一条。这个数就是融合的**全部**可争取空间。")
    for k in (10, 20, 50):
        row = table[k]
        print(f"\n  K={k}：")
        print(f"    CuraLoc {row['curaloc']}，函数序 {row['functions']}，"
              f"并集 {row['union']}")
        print(f"    融合最多能到 {row['union']}（+{row['union'] - max(row['curaloc'], row['functions'])}"
              f"），但这是**上界**：要求两条序在每一个名次上都不冲突。")

    print("\n=== 与 029 文件层的融合增益对照 ===")
    print("  029 `A4_fusion` 文件层：候选 gold 259 → 281（+22，McNemar p=0.0001）")
    k20 = table[20]
    print(f"  函数层并集上界 @20：{k20['union']} vs 较强单条 {max(k20['curaloc'], k20['functions'])}"
          f"（互补 {k20['union'] - max(k20['curaloc'], k20['functions'])}）")

    print("\n=== CuraLoc 独有 vs 函数序独有：谁在补谁 ===")
    for k in (10, 20, 50):
        row = table[k]
        stage_c = Counter(d030.get(key, "?")
                          for iid in iids
                          for key in (set((iid, a, b) for a, b in map(tuple, d027[iid]["ordered_keys"][:k]))
                                      & gold[iid])
                          - (set((iid, a, b) for a, b in map(tuple, d031[iid]["top"][str(k)])) & gold[iid]))
        stage_f = Counter(d030.get(key, "?")
                          for iid in iids
                          for key in (set((iid, a, b) for a, b in map(tuple, d031[iid]["top"][str(k)]))
                                      & gold[iid])
                          - (set((iid, a, b) for a, b in map(tuple, d027[iid]["ordered_keys"][:k]))
                             & gold[iid]))
        print(f"  K={k:<3d} CuraLoc 独有 {row['curaloc_only']:3d} {dict(stage_c)}")
        print(f"       函数序独有 {row['functions_only']:3d} {dict(stage_f)}")

    out = ROOT / "runs/curaloc-base/032-function-fusion" / "20261118-union300"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(
        {"tasks": len(iids), "gold": total, "ks": list(KS), "table": table,
         "note": "union 是上界；真正的 interleave/rrf 需要带完整名次的重跑"},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写 {out.relative_to(ROOT)}/summary.json")


if __name__ == "__main__":
    main()
