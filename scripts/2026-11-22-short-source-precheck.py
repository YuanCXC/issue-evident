"""Zero-call verification of the frozen 100 evidence payloads.

Checks, for every candidate that carries source evidence:
  1. the recorded line range is inside the file
  2. the recorded text is exactly that slice of the stored file (no off-by-one, no drift)
  3. the token count matches the real encoding and is within the 128-token budget
  4. the cited function name actually exists in the file's symbol table

Read-only. No API calls.
"""
from __future__ import annotations

import gc
import json
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import tiktoken

import memguard
from curaloc import Repository
from src.config.paths import PATHS

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
ENCODING = tiktoken.get_encoding("o200k_base")
BUDGET = 128


def tokens(text):
    return len(ENCODING.encode_ordinary(text))


def main():
    memguard.watch(2400)
    with sqlite3.connect(PATHS.db, uri=True) as db:
        checked = bad_range = bad_text = bad_tokens = bad_symbol = 0
        rows, per_task = [], []
        for n, p in enumerate(sorted((RUN / "inputs").iterdir()), 1):
            entry = json.loads(p.read_text(encoding="utf-8"))
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                evid = [c for c in entry["candidates"] if "source" in c]
                task_bad = 0
                for c in evid:
                    checked += 1
                    lines = repo.source[c["path"]].splitlines()
                    lo, hi = (int(x) for x in c["lines"].split("-"))
                    if not (1 <= lo <= hi <= len(lines)):
                        bad_range += 1
                        task_bad += 1
                        print(f"BAD RANGE {entry['iid']} {c['path']} {c['lines']} len={len(lines)}")
                        continue
                    if "\n".join(lines[lo - 1:hi]) != c["source"]:
                        bad_text += 1
                        task_bad += 1
                        print(f"TEXT MISMATCH {entry['iid']} {c['path']} {c['lines']}")
                        continue
                    real = tokens(c["source"])
                    if real != c["tokens"] or real > BUDGET:
                        bad_tokens += 1
                        task_bad += 1
                        print(f"TOKEN {entry['iid']} {c['path']} stored={c['tokens']} real={real}")
                    names = {repo.symbols[sid].name for sid in repo.by_file.get(c["path"], [])}
                    if c["function"] not in names:
                        bad_symbol += 1
                        task_bad += 1
                        print(f"SYMBOL {entry['iid']} {c['path']} {c['function']}")
                per_task.append({"iid": entry["iid"], "evidence": len(evid), "bad": task_bad})
                rows.append({"iid": entry["iid"], "evidence": len(evid),
                             "empty": entry["empty_evidence"],
                             "whole": entry["whole_bodies"],
                             "windowed": entry["windowed"],
                             "est_paths": entry["estimates"]["paths"],
                             "est_source": entry["estimates"]["source"]})
            finally:
                del repo
                gc.collect()
            memguard.check(2400, entry["iid"])
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {entry['iid']} evid={len(evid)} bad={task_bad} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    summary = {
        "tasks": len(rows),
        "evidence_entries_checked": checked,
        "bad_line_ranges": bad_range,
        "text_mismatches": bad_text,
        "token_mismatches": bad_tokens,
        "unknown_symbols": bad_symbol,
        "tasks_with_any_error": sum(1 for r in per_task if r["bad"]),
        "evidence_per_task_median": statistics.median([r["evidence"] for r in rows]),
        "empty_per_task_median": statistics.median([r["empty"] for r in rows]),
        "est_source_median": statistics.median([r["est_source"] for r in rows]),
        "est_source_max": max(r["est_source"] for r in rows),
        "est_paths_median": statistics.median([r["est_paths"] for r in rows]),
        "details": rows,
    }
    (RUN / "precheck.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
