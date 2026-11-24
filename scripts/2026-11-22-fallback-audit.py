"""Retry the 604-snippet fallback audit with the indentation defect fixed.

The first attempt reported 604 of 604 snippets as tokenize failures and zero missed names,
which is vacuous: the audit sliced the stored line range straight out of the file, so a method
kept its leading indentation and tokenize raised IndentationError on every snippet. Dedenting
first makes the comparison meaningful.

Question answered here: when the 102 scorer fell back to the regex path, how many NAME tokens
did it miss relative to a real lexer over the same lines?
"""
from __future__ import annotations

import gc
import io
import json
import sqlite3
import sys
import textwrap
import tokenize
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
    "sel103b", ROOT / "scripts/2026-11-22-selective-evidence.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/103-anchor-attribution/20261122-attribution42"


def lex_names(text):
    """NAME tokens of a text fragment, dedented first so a method body parses."""
    try:
        return {tok.string for tok in tokenize.generate_tokens(
            io.StringIO(textwrap.dedent(text)).readline)
            if tok.type == tokenize.NAME}, True
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return set(), False


def main():
    memguard.watch(2400)
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e

    totals = {"fallback_snippets": 0, "lex_ok": 0, "lex_fail": 0,
              "names_missed_total": 0, "snippets_with_miss": 0}
    per_task = {}
    examples = []

    with sqlite3.connect(PATHS.db, uri=True) as db:
        for n, iid in enumerate(sorted(entries), 1):
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                for c in entry["candidates"]:
                    if "source" not in c:
                        continue
                    fallback_names, used_fallback = sel.code_names(c["source"])
                    if not used_fallback:
                        continue
                    path = c["path"]
                    text = repo.source.get(path)
                    if text is None:
                        continue
                    lo, hi = (int(x) for x in c["lines"].split("-"))
                    region = "\n".join(text.splitlines()[lo - 1:hi])
                    lexed, ok = lex_names(region)
                    totals["fallback_snippets"] += 1
                    cell = per_task.setdefault(iid, {"fallback": 0, "lex_ok": 0,
                                                     "lex_fail": 0, "missed": 0})
                    cell["fallback"] += 1
                    if not ok:
                        totals["lex_fail"] += 1
                        cell["lex_fail"] += 1
                        continue
                    totals["lex_ok"] += 1
                    cell["lex_ok"] += 1
                    missed = lexed - fallback_names
                    if missed:
                        totals["snippets_with_miss"] += 1
                        totals["names_missed_total"] += len(missed)
                        cell["missed"] += len(missed)
                        if len(examples) < 8:
                            examples.append({"iid": iid, "path": path, "lines": c["lines"],
                                             "missed": sorted(missed)[:10]})
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {iid} rss={memguard.rss_mb():.0f}MiB", flush=True)

    report = {"totals": totals, "examples": examples,
              "tasks_with_any_miss": {k: v for k, v in per_task.items() if v["missed"]}}
    (OUT / "fallback_audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"totals": totals, "n_tasks_with_miss": len(report["tasks_with_any_miss"]),
                      "examples": examples[:8]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
