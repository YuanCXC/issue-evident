"""105 zero-call: is there any independent task available at all?

The plan asks to evaluate the frozen path-model arm on tasks that took no part in the design,
against the mechanical methods already measured. That requires candidates outside the 42
S1-missed Lite tasks. This checks, without any model call, exactly which tasks have everything
needed (snapshot + issue + gold) and how they partition into used and unused.

Requirements checked per task set:
  - an instance in the issues jsonl (problem statement)
  - a snapshot mapping (so S1 can be computed)
  - a snapshot in the runtime benchmark database
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

from src.config.paths import PATHS

DEV = ROOT / "data/原始数据/SWE-bench/jsonl/dev.jsonl"
LITE = ROOT / "data/处理数据/公开基准/swebenchlitevalidated.json"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
DESIGN42 = ROOT / "runs/s2-recovery/100-short-source/20261122-source42/inputs"


def main():
    issues = {r["instance_id"]: r
              for r in (json.loads(l) for l in open(PATHS.issues_jsonl, encoding="utf-8"))}
    snapshots = {r["iid"]: r["snapshot_id"]
                 for r in (json.loads(l) for l in open(PATHS.derived_snapshot_map, encoding="utf-8"))}
    lite = json.loads(LITE.read_text(encoding="utf-8"))
    lite_ids = set(lite["instance_ids"])
    dev_ids = ({json.loads(l)["instance_id"] for l in open(DEV, encoding="utf-8")}
               if DEV.exists() else set())
    frozen_rows = [json.loads(l) for l in open(FROZEN, encoding="utf-8")]
    frozen_ids = {r["iid"] for r in frozen_rows}
    design = {p.stem for p in DESIGN42.iterdir()}

    with sqlite3.connect(PATHS.db, uri=True) as db:
        db_ids = {row[0] for row in db.execute("SELECT snapshot_id FROM snapshots")}

    def usable(ids):
        return {i for i in ids if i in issues and i in snapshots and snapshots[i] in db_ids}

    report = {
        "issues_jsonl": len(issues),
        "snapshot_map": len(snapshots),
        "db_snapshots": len(db_ids),
        "lite300": len(lite_ids),
        "dev225": len(dev_ids),
        "lite_usable": len(usable(lite_ids)),
        "dev_usable": len(usable(dev_ids)),
        "dev_intersect_lite": len(dev_ids & lite_ids),
        "frozen_045_rows": len(frozen_ids),
        "design42": len(design),
    }

    # partition the usable Lite tasks by S1 outcome
    s1_missed = {r["iid"] for r in frozen_rows
                 if not (set(r["gold_files"]) & set(r["files"][:10]))}
    s1_hit = frozen_ids - s1_missed
    report.update({
        "lite_s1_missed": len(s1_missed),
        "lite_s1_hit": len(s1_hit),
        "lite_in_045_missing": sorted(usable(lite_ids) - frozen_ids),
        "design_equals_lite_s1_missed": design == s1_missed,
        "design_minus_s1_missed": sorted(design - s1_missed),
        "s1_missed_minus_design": sorted(s1_missed - design),
    })

    # dev tasks: usable, and not overlapping the design set
    dev_usable = usable(dev_ids)
    report.update({
        "dev_usable_ids_sample": sorted(dev_usable)[:5],
        "dev_usable_not_in_lite": len(dev_usable - lite_ids),
        "dev_usable_not_in_design": len(dev_usable - design),
    })

    out = ROOT / "runs/s2-recovery/105-independent-pool/20261123-pool"
    out.mkdir(parents=True, exist_ok=True)
    (out / "pool.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
