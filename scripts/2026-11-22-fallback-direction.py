"""Is the regex fallback ever WRONG in the other direction: adding non-code tokens?

The earlier audit showed all 604 fallback snippets fail to lex, because 075's sliding window
slices mid-expression. That makes the fallback the expected path, not a bug. But a window that
lands inside a docstring gets its prose tokenised as identifiers, which inflates scores.

This measures how often a fallback snippet's regex names are NOT code names. Reference: the
same line range taken from the file and lexed after dedent, restricted to the lines that are
actual code.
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
    "sel105", ROOT / "scripts/2026-11-22-selective-evidence.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/103-anchor-attribution/20261122-attribution42"


def region_code_names(text, lo, hi):
    """CODE names in file lines lo..hi. Lex the WHOLE file and keep tokens in range."""
    names = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.NAME and lo <= tok.start[0] <= hi:
                names.add(tok.string)
        return names, True
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return set(), False


def main():
    memguard.watch(2400)
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e

    totals = {"fallback": 0, "whole_file_lex_ok": 0, "whole_file_lex_fail": 0,
              "snippets_with_extra": 0, "extra_names_total": 0,
              "snippets_with_missing": 0, "missing_names_total": 0}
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
                    got, used_fallback = sel.code_names(c["source"])
                    if not used_fallback:
                        continue
                    totals["fallback"] += 1
                    text = repo.source.get(c["path"])
                    if text is None:
                        continue
                    lo, hi = (int(x) for x in c["lines"].split("-"))
                    real, ok = region_code_names(text, lo, hi)
                    if not ok:
                        totals["whole_file_lex_fail"] += 1
                        continue
                    totals["whole_file_lex_ok"] += 1
                    extra = got - real
                    missing = real - got
                    if extra:
                        totals["snippets_with_extra"] += 1
                        totals["extra_names_total"] += len(extra)
                        if len(examples) < 10:
                            examples.append({"iid": iid, "path": c["path"],
                                             "lines": c["lines"], "extra": sorted(extra)[:10],
                                             "first_line": text.splitlines()[lo - 1][:70]})
                    if missing:
                        totals["snippets_with_missing"] += 1
                        totals["missing_names_total"] += len(missing)
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {iid} rss={memguard.rss_mb():.0f}MiB", flush=True)

    report = {"totals": totals, "examples": examples}
    (OUT / "fallback_direction.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(totals, ensure_ascii=False, indent=2))
    print()
    for e in examples:
        print(f"  {e['iid']:34s} {e['path'][:44]:44s} {e['lines']}")
        print(f"     extra: {e['extra']}")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
