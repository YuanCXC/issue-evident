"""104 zero-call precheck: does a literal-message rule generalise to tasks it never saw?

Provenance, stated plainly: the rule below was designed AFTER reading the seven attributed
cases, three of which showed a perfect literal match (E028, E108, "no number is assigned", each
in exactly 1 of 50 candidates and that one being the target). Designing a rule after seeing
cases is fitting, so the only honest test is a held-out one.

The seven attributed tasks are excluded from every reported number. Everything below is
computed on the 35 tasks that took no part in the attribution, and the same numbers are also
printed for all 42 so the difference is visible.

RULE (frozen before this script was run):

  R1  Literal extraction from the issue, newline-normalised, prose included:
        a) error/check codes: \\b[A-Z]{1,3}\\d{2,4}\\b, minus a small denylist of things that are
           not messages (HTTP verbs, GET/POST, PEP, UTF, and pure years like 2023)
        b) quoted messages: text inside backticks, or inside matched single/double quotes, that
           is at least 12 characters long and contains a space. This is what separates a real
           warning string from an identifier.
  R2  Match: a literal counts for a candidate when it appears verbatim (case sensitive) in that
      candidate's FULL file text. Comments and docstrings are allowed to match, because the
      messages being searched are themselves prose.
  R3  Weight: log(51 / (1 + df)) per literal, df over the 50 candidates; each literal counted
      once per candidate; a candidate's score is the sum over literals it contains.
  R4  Selection: candidates with score > 0, sorted by (score desc, table order), at most 8.
  R5  Control: the first 8 candidates in S1 table order that have a stored snippet, i.e. the
      same control 102 used, so the comparison is unchanged.

Reported: target exposure (treatment vs control) on held-out 35, on all 42, and the subset
where paths missed a target that is in the table.
"""
from __future__ import annotations

import gc
import json
import math
import re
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
OUT = ROOT / "runs/s2-recovery/104-literal-message/20261122-precheck42"
SLOTS = 50
MAX_FILES = 8

ATTRIBUTED = {
    "django__django-11630", "django__django-12184", "django__django-16400",
    "django__django-16816", "matplotlib__matplotlib-25332",
    "sphinx-doc__sphinx-8474", "sympy__sympy-13895",
}

CODE = re.compile(r"\b([A-Z]{1,3}\d{2,4})\b")
DENY = {"HTTP", "GET", "POST", "PUT", "PATCH", "DELETE", "PEP", "UTF", "RFC", "ISO"}
TICK = re.compile(r"`([^`\n]{12,200})`")
QUOTED = re.compile(r'"[^"\n]{12,200}"|\'[^\'\n]{12,200}\'')


def literals(issue):
    """R1: error/check codes plus quoted messages that look like human-readable text."""
    text = issue.replace("\r\n", "\n").replace("\r", "\n")
    out = set()
    for m in CODE.finditer(text):
        code = m.group(1)
        if code in DENY or (code.isdigit() and len(code) == 4 and code.startswith("20")):
            continue
        out.add(code)
    for rx in (TICK, QUOTED):
        for m in rx.finditer(text):
            s = m.group(0).strip("`\"'").strip()
            if len(s) >= 12 and " " in s:
                out.add(s)
    return sorted(out)


def main():
    memguard.watch(2400)
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    board100 = json.loads((RUN / "board.json").read_text(encoding="utf-8"))
    by = {(d["iid"], d["arm"]): d for d in board100["detail"]}

    rows = []
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for n, iid in enumerate(sorted(entries), 1):
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                lits = literals(entry["issue"])
                paths = [t["path"] for t in entry["table"]]
                gold = set(entry["gold_targets"])
                text = {p: repo.source.get(p, "") for p in paths}
                df = {l: sum(1 for p in paths if l in text[p]) for l in lits}
                weight = {l: math.log((SLOTS + 1) / (1 + df[l])) for l in lits}
                score = {p: sum(weight[l] for l in lits if l in text[p]) for p in paths}
                order = {p: i for i, p in enumerate(paths)}
                ranked = sorted((p for p in score if score[p] > 0),
                                key=lambda p: (-score[p], order[p]))
                treat = ranked[:MAX_FILES]
                ctrl = paths[:MAX_FILES]
                rows.append({
                    "iid": iid, "attributed": iid in ATTRIBUTED,
                    "target_in_table": bool(gold & set(paths)),
                    "a_hit": by[(iid, "paths")]["hit"],
                    "n_literals": len(lits), "literals": lits[:12],
                    "n_matched_any": sum(1 for l in lits if df[l]),
                    "treat_gold": [g for g in gold if g in treat],
                    "ctrl_gold": [g for g in gold if g in ctrl],
                    "treat_count": len(treat),
                    "gold_score": round(max((score.get(g, 0) for g in gold), default=0), 3),
                    "gold_rank": next((i for i, p in enumerate(ranked, 1) if p in gold), None),
                })
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {iid} lits={len(lits)} rss={memguard.rss_mb():.0f}MiB",
                      flush=True)

    def block(sel_rows, label):
        return {"label": label, "tasks": len(sel_rows),
                "treat_exposed": sum(1 for r in sel_rows if r["treat_gold"]),
                "ctrl_exposed": sum(1 for r in sel_rows if r["ctrl_gold"]),
                "tasks_with_any_literal": sum(1 for r in sel_rows if r["n_literals"]),
                "tasks_where_a_literal_matched": sum(1 for r in sel_rows if r["n_matched_any"]),
                "gold_scored_positive": sum(1 for r in sel_rows if r["gold_score"] > 0)}

    held = [r for r in rows if not r["attributed"]]
    report = {
        "rule": "literal codes + quoted messages; full-file verbatim match; log(51/(1+df)); top 8",
        "attributed_excluded": sorted(ATTRIBUTED),
        "blocks": {
            "heldout35": block(held, "held-out 35 (no attribution)"),
            "heldout35_in_table": block([r for r in held if r["target_in_table"]],
                                        "held-out, target in table"),
            "heldout35_missed": block([r for r in held
                                       if r["target_in_table"] and not r["a_hit"]],
                                      "held-out, target in table and paths missed"),
            "all42": block(rows, "all 42 (contaminated)"),
            "attributed7": block([r for r in rows if r["attributed"]],
                                 "attributed 7 (fitted)"),
        },
        "detail": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "precheck.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "detail"},
                     ensure_ascii=False, indent=2))
    print()
    print("=== held-out tasks where a literal matched ===")
    for r in held:
        if r["n_matched_any"]:
            print(f"  {r['iid']:38s} lits={r['n_literals']:2d} matched={r['n_matched_any']:2d} "
                  f"gold_score={r['gold_score']:6.2f} gold_rank={r['gold_rank']} "
                  f"treat={bool(r['treat_gold'])} ctrl={bool(r['ctrl_gold'])} a_hit={r['a_hit']}")


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
