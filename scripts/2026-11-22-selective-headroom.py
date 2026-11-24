"""Is the anchor signal weak, or is the one-function snippet too narrow?

The 102 gate failed. Two explanations survive, and they imply opposite next steps:

  H1 signal  the issue's code identifiers barely appear in the target file at all
  H2 snippet  they do appear in the target file, but not inside the single function that 075's
             rule picked, so the 128-token evidence never shows them

This reruns the anchor match against the FULL file text of all 50 candidates, using the same
anchor extraction and the same code-token confirmation. Zero API calls. Read-only.

Deliberately not used to re-select evidence: the rule stays frozen. This only measures how much
headroom a different snippet policy would have.
"""
from __future__ import annotations

import gc
import json
import math
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util

import memguard
from curaloc import Repository
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "sel102", ROOT / "scripts/2026-11-22-selective-evidence.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/102-selective-evidence/20261122-headroom42"
SLOTS = 50
MAX_FILES = 8


def main():
    memguard.watch(2400)
    pre = json.loads((ROOT / "runs/s2-recovery/102-selective-evidence/20261122-precheck42/precheck.json")
                     .read_text(encoding="utf-8"))
    missed = {r["iid"] for r in pre["detail"] if r["target_in_table"] and not r["a_hit"]}

    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e

    rows = []
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for n, iid in enumerate(sorted(entries), 1):
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                anchors = sel.issue_anchors(entry["issue"])
                gold = set(entry["gold_targets"])
                paths = [t["path"] for t in entry["table"]]
                # same code-token confirmation, but over the whole file
                names = {}
                for p in paths:
                    text = repo.source.get(p)
                    if text is None:
                        continue
                    got, _ = sel.code_names(text)
                    names[p] = got
                df = {a: sum(1 for got in names.values() if a in got) for a in anchors}
                weight = {a: math.log((SLOTS + 1) / (1 + df[a])) for a in anchors}
                score = {p: sum(weight[a] for a in anchors if a in got)
                         for p, got in names.items()}
                order = {p: i for i, p in enumerate(paths)}
                ranked = sorted((p for p in score if score[p] > 0),
                                key=lambda p: (-score[p], order[p]))
                top8 = set(ranked[:MAX_FILES])
                gold_score = max((score.get(g, 0.0) for g in gold), default=0.0)
                gold_rank = next((i for i, p in enumerate(ranked, 1) if p in gold), None)
                # where does the gold sit among scored files
                above = sum(1 for p in ranked if score[p] > gold_score)
                rows.append({
                    "iid": iid, "missed_by_paths": iid in missed,
                    "n_anchors": len(anchors), "n_scored_full": len(ranked),
                    "gold_score_full": round(gold_score, 3),
                    "gold_rank_full": gold_rank,
                    "files_above_gold": above,
                    "gold_in_top8_full": bool(top8 & gold),
                })
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {iid} anchors={len(anchors)} "
                      f"gold_score={rows[-1]['gold_score_full']} "
                      f"rss={memguard.rss_mem() if hasattr(memguard,'rss_mem') else memguard.rss_mb():.0f}MiB",
                      flush=True)

    def summarize(sel_rows, label):
        return {
            "label": label, "tasks": len(sel_rows),
            "gold_scored_above_zero": sum(1 for r in sel_rows if r["gold_score_full"] > 0),
            "gold_in_top8_full_file": sum(1 for r in sel_rows if r["gold_in_top8_full"]),
            "mean_files_above_gold": round(statistics.mean(
                [r["files_above_gold"] for r in sel_rows if r["gold_score_full"] > 0]), 2)
                if any(r["gold_score_full"] > 0 for r in sel_rows) else None,
        }

    report = {
        "note": "full-file anchor match; the frozen rule was NOT re-run with this scope",
        "all42": summarize(rows, "all 42"),
        "missed11": summarize([r for r in rows if r["missed_by_paths"]], "missed 11"),
        "detail": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "headroom.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "detail"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
