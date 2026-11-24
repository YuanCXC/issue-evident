"""103 pass 2: mechanical verification of each clue against real source positions.

For each of the seven zero-score cases, check whether a *fixed* rule could walk from an
observable issue clue to the responsible file, and whether that walk separates the target from
the other 49 candidates. Every claim gets one issue excerpt and one source location.

Not a re-scoring run: the 102 rule stays frozen. This only records where things are.
"""
from __future__ import annotations

import gc
import io
import json
import re
import sqlite3
import sys
import tokenize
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

CHECK_ID = re.compile(r"\b([A-Z]{1,3}\d{2,4})\b")
DOCTEST = re.compile(r"^\s*>>> ", re.M)


def lines_with(text, needle):
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if needle in line:
            out.append(i)
    return out


def main():
    memguard.watch(2400)
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    attr = json.loads((OUT / "attribution.json").read_text(encoding="utf-8"))
    attr_by = {t["iid"]: t for t in attr["tasks"]}

    findings = []
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for iid in sorted(attr_by):
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                gold = next(iter(sorted(set(entry["gold_targets"]))))
                paths = [t["path"] for t in entry["table"]]
                issue = entry["issue"].replace("\r\n", "\n")
                gtext = repo.source[gold]
                snippet = attr_by[iid]["target_snippet"]
                lo, hi = (int(x) for x in snippet["lines"].split("-"))

                # 1. error / check codes anywhere in the issue (prose included)
                codes = sorted({m.group(1) for m in CHECK_ID.finditer(issue)
                                if not m.group(1).startswith(("HTTP", "GET", "POST"))})
                code_hits = {}
                for code in codes:
                    gl = lines_with(gtext, code)
                    if gl:
                        code_hits[code] = gl[:6]

                # 2. doctest blocks without fences
                doctest_lines = [m.start() for m in DOCTEST.finditer(issue)]

                # 3. where each traceback frame's module sits relative to the candidates
                frames = re.findall(r'File "[^"]*/(django|sphinx|sympy|matplotlib|sklearn|pylint|'
                                    r'pytest[^/"]*)/([^"]+\.py)", line \d+, in (\w+)', issue)
                frame_files = sorted({f"{a}/{b}" for a, b, _ in frames})

                # 4. for the window cases: where the anchor really lives in the target file
                window_evidence = {}
                for a in attr_by[iid]["per_anchor"]:
                    if a["outside_window"]:
                        window_evidence[a["anchor"]] = {
                            "lines": a["outside_window"][:8], "snippet": f"{lo}-{hi}",
                            "in_file_lines": len(gtext.splitlines())}

                findings.append({
                    "iid": iid, "gold": gold,
                    "gold_in_candidates": gold in paths,
                    "gold_slot": attr_by[iid]["gold_slot"],
                    "snippet_lines": f"{lo}-{hi}",
                    "snippet_function": snippet["function"],
                    "issue_check_codes": codes,
                    "codes_found_in_target": code_hits,
                    "doctest_block_lines": len(doctest_lines),
                    "traceback_frame_files": frame_files,
                    "traceback_files_that_are_candidates": [
                        f for f in frame_files if f in paths],
                    "traceback_hits_target": gold in frame_files,
                    "window_evidence": window_evidence,
                })
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)

    (OUT / "pass2.json").write_text(
        json.dumps({"findings": findings}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    for f in findings:
        print("=" * 76)
        print(f"{f['iid']}  gold={f['gold']}  slot={f['gold_slot']}")
        print(f"  snippet: {f['snippet_function']} lines {f['snippet_lines']}")
        print(f"  check codes in issue: {f['issue_check_codes']}")
        print(f"  codes found in target: {f['codes_found_in_target']}")
        print(f"  doctest block: {f['doctest_block_lines']} lines")
        print(f"  traceback files: {f['traceback_frame_files'][:5]}")
        print(f"  of which candidates: {f['traceback_files_that_are_candidates'][:5]}")
        print(f"  traceback hits target: {f['traceback_hits_target']}")
        for k, v in f["window_evidence"].items():
            print(f"  outside window: {k} at {v['lines']} (snippet {v['snippet']} of {v['in_file_lines']})")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
