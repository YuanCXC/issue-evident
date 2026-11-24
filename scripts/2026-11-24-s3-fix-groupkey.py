"""修复 115 落盘产物里被误拆成字符数组的分组键（纯字符串拼接，可逆）。

`list(key[0])` 把 `copy.copy` 写成了 ["c","o","p","y",".","c","o","p","y"]。
分组本身在内存里按原字符串比较，所以 K 读数不受影响；只是产物不可读。
用 ''.join() 即可还原，不必重跑。

用法：
  python scripts/2026-11-24-s3-fix-groupkey.py            # 只报告
  python scripts/2026-11-24-s3-fix-groupkey.py --apply    # 就地修复
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [
    ROOT / "runs/s3-function-locator/115-evidence-dedup/20261124-forwarder-dedup/rows.jsonl",
    ROOT / "runs/s3-function-locator/115-evidence-dedup/20261124-rank-probe/rank_probe.jsonl",
]


def repair(row):
    changed = 0
    for g in row.get("stats", {}).get("groups_fired", []):
        if isinstance(g.get("key"), list):
            g["key"] = "".join(g["key"])
            changed += 1
    for g in row.get("groups", []):
        if isinstance(g.get("key"), list):
            g["key"] = "".join(g["key"])
            changed += 1
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    for path in TARGETS:
        if not path.exists():
            print(f"skip (missing): {path}")
            continue
        rows = [json.loads(l) for l in path.open(encoding="utf-8") if l.strip()]
        fixed = sum(repair(r) for r in rows)
        print(f"{path.relative_to(ROOT)}: {len(rows)} rows, {fixed} group keys repaired")
        if args.apply and fixed:
            path.write_bytes("".join(
                json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8"))

    if not args.apply:
        print("\n(--apply 未给，文件未改动)")


if __name__ == "__main__":
    main()
