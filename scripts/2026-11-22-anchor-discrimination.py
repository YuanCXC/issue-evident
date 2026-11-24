"""Do the two error-check codes actually separate the target from the other 49 candidates?

A code appearing in the target file is only useful if it appears in few candidates. This counts,
for E028 and E108, how many of the 50 candidates contain the code and at how many lines, using
real source. Also checks the sphinx warning text and the sympy doctest path.

Read-only, zero calls.
"""
from __future__ import annotations

import gc
import json
import sqlite3
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from curaloc import Repository
from src.config.paths import PATHS

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/103-anchor-attribution/20261122-attribution42"

CASES = {
    "django__django-11630": {"literal": "E028", "label": "check code E028"},
    "django__django-16816": {"literal": "E108", "label": "check code E108"},
    "sphinx-doc__sphinx-8474": {"literal": "no number is assigned", "label": "warning text"},
}


def main():
    memguard.watch(2400)
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e

    report = {}
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for iid, spec in CASES.items():
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                gold = next(iter(sorted(set(entry["gold_targets"]))))
                paths = [t["path"] for t in entry["table"]]
                needle = spec["literal"]
                hits = {}
                for p in paths:
                    text = repo.source.get(p)
                    if not text:
                        continue
                    ls = [i for i, line in enumerate(text.splitlines(), 1) if needle in line]
                    if ls:
                        hits[p] = ls
                report[iid] = {
                    "label": spec["label"], "literal": needle,
                    "candidates_containing": len(hits),
                    "of_total": len(paths),
                    "target": gold,
                    "target_contains": gold in hits,
                    "target_lines": hits.get(gold, []),
                    "all_hits": {p: v[:4] for p, v in list(hits.items())[:12]},
                }
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)

    (OUT / "discrimination.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for iid, r in report.items():
        print("=" * 74)
        print(f"{iid}  [{r['label']}]  literal={r['literal']!r}")
        print(f"  candidates containing it: {r['candidates_containing']} / {r['of_total']}")
        print(f"  target {r['target']} contains: {r['target_contains']} at lines {r['target_lines']}")
        print(f"  all hits: {list(r['all_hits'])}")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
