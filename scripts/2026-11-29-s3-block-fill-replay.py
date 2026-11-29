"""138 零调用回放：不读源码，只用 134 / 135 的缓存核对「池外 19 个目标」与换块后的候选覆盖。

对接：
  runs/s3-function-locator/134-frozen-groups/20261128T1838-arms/rows.jsonl   (全窗 A 的前 7 个)
  runs/s3-function-locator/135-scope-nav/20261128T2237-precheck/tasks.jsonl  (块清单与 id_to_block)
  runs/s3-function-locator/135-scope-nav/20261128T2245-nav/rows.jsonl        (所选块)

复算五件事：
  ① 137 候选池之外的窗内目标有几个；
  ② 其中几个是「135 选到了正确作用域、却漏了同一作用域的另一块」；
  ③ 几个就在前 7 个函数所在的块里、只是 135 没选那个块；
  ④ 保留前 3 块、把第 4 块换成前 7 个中最先出现且未查阅的块后，候选覆盖 14 → ? 原有的是否都保住；
  ⑤ 候选函数总数增加多少（不含 token 预算约束）。

用法：
  python scripts/2026-11-29-s3-block-fill-replay.py
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "runs/s3-function-locator"
PRE135 = R / "135-scope-nav/20261128T2237-precheck/tasks.jsonl"
RUN135 = R / "135-scope-nav/20261128T2245-nav/rows.jsonl"
RUN134 = R / "134-frozen-groups/20261128T1838-arms/rows.jsonl"
RUN137 = R / "137-executable-source/20261129T1108-supp/rows.jsonl"

KEEP = 7
BASE_BLOCKS = 3


def rows(path):
    return [json.loads(l) for l in path.open(encoding="utf-8") if l.strip()]


def by_iid(path):
    return {r["iid"]: r for r in rows(path)}


def pool_of(task, picked, keep):
    """候选池 = 所选块内函数 − 已保留的 7 个，按 块 ID → 块内顺序。"""
    kset, out = set(keep), []
    for bid in picked:
        for vid in task["blocks"][bid - 1]["start_ids"]:
            if vid not in kset and vid not in out:
                out.append(vid)
    return out


def kept_of(r134, iid):
    kept = []
    for vid in r134[iid]["arms"]["A"]["picks"][:KEEP]:
        if vid not in kept:
            kept.append(vid)
    return kept


def main():
    tasks = rows(PRE135)
    r134, r135, r137 = by_iid(RUN134), by_iid(RUN135), by_iid(RUN137)

    out_pool, same_scope, in_kept_block, other = [], [], [], []
    base_cov = new_cov = base_n = new_n = 0
    kept_ok = sum_new_tasks = 0
    gains = []
    for task in tasks:
        iid = task["iid"]
        i2b = {int(k): v for k, v in task["id_to_block"].items()}
        keep = kept_of(r134, iid)
        picked = r135[iid]["picked_blocks"]
        tgt = {x["win_rank"] for x in task["targets_window"]}

        base = pool_of(task, picked, keep)
        base_hits = tgt & set(base)
        base_cov += len(base_hits)
        base_n += len(base)

        # 第 4 块替换规则：前 7 个中最早出现、其块不在前 3 块内的那个块；
        # 只有 2 个查阅块的题没有第 4 块，原样沿用
        head = picked[:BASE_BLOCKS]
        repl = None
        if len(picked) >= 4:
            for vid in keep:
                bid = i2b.get(vid)
                if bid is not None and bid not in head:
                    repl = bid
                    break
        newp = head + [repl] if repl is not None else picked
        new = pool_of(task, newp, keep)
        new_hits = tgt & set(new)
        new_cov += len(new_hits)
        new_n += len(new)
        kept_ok += base_hits <= new_hits
        added = sorted(new_hits - base_hits)
        if added:
            sum_new_tasks += 1
            gains.append((iid, added))

        for vid in sorted(tgt - set(base) - set(keep)):
            bid = i2b.get(vid)
            blk = task["blocks"][bid - 1] if bid else None
            scope_of = [(b, task["blocks"][b - 1]) for b in picked]
            hit_scope = [b for b, o in scope_of
                         if blk and o["path"] == blk["path"] and o["name"] == blk["name"]]
            kept_block = sorted({i2b[k] for k in keep if i2b.get(k) == bid})
            out_pool.append((iid, vid))
            if hit_scope:
                same_scope.append((iid, vid, hit_scope))
            elif kept_block:
                in_kept_block.append((iid, vid, kept_block))
            else:
                other.append((iid, vid))

    print("== 池外窗内目标")
    print("  total", len(out_pool))
    print("  同一作用域、135 漏了另一块", len(same_scope), same_scope)
    print("  就在前 7 个函数所在块里（含上面那 1 个）",
          len(in_kept_block) + len(same_scope),
          [x[:2] for x in in_kept_block] + [x[:2] for x in same_scope])
    print("  其余", len(other))
    print()
    print("== 换第 4 块（不含 token 预算约束）")
    print(f"  候选覆盖 {base_cov} -> {new_cov}")
    print("  原有目标全保住", kept_ok, "/", len(tasks))
    print(f"  候选函数总数 {base_n} -> {new_n} "
          f"({(new_n - base_n) / base_n * 100:+.2f}%)")
    print("  有新增目标的题", sum_new_tasks, gains)
    print()
    print("== 137 已补回的 8 个目标是否仍可选")
    got137 = {(iid, v) for iid, r in r137.items() for v in r["recovered"]}
    lost = []
    for iid, vid in sorted(got137):
        task = next(t for t in tasks if t["iid"] == iid)
        i2b = {int(k): v for k, v in task["id_to_block"].items()}
        keep = kept_of(r134, iid)
        picked = r135[iid]["picked_blocks"]
        head = picked[:BASE_BLOCKS]
        repl = None
        if len(picked) >= 4:
            repl = next((i2b[k] for k in keep
                         if i2b.get(k) is not None and i2b[k] not in head), None)
        newp = head + [repl] if repl is not None else picked
        if vid not in set(keep) | set(pool_of(task, newp, keep)):
            lost.append((iid, vid))
    print("  total", len(got137), "不可选", len(lost), lost)
    print()
    print("== 块数分布（135 所选）", dict(Counter(len(r135[t["iid"]]["picked_blocks"])
                                          for t in tasks)))


if __name__ == "__main__":
    main()
