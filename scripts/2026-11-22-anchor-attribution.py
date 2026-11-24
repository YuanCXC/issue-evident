"""103 zero-call attribution for the seven zero-score targets in 102.

Scope: the seven tasks from 102 where the gold target's anchor score was exactly 0. Three of
them yielded no anchors at all; four yielded anchors but none landed in the target's stored
snippet. The two that turn positive under whole-file scoring (matplotlib-25332, sphinx-8474)
are the priority, because a positive score that still misses the window is a window problem
rather than a signal problem.

Pass 1 and pass 2 are separated on purpose. This script only produces the mechanical facts for
pass 2; the clue reading in pass 1 is done from the issue text alone, before these facts are
consulted. Nothing here changes the frozen 102 rule or re-selects evidence.

Mechanical outputs per task:
  - the anchors that pass 1 is allowed to see (fences, inline code, traceback frames)
  - the target's stored snippet: qualified function, line range, token count, and whether its
    own names came from tokenize or from the regex fallback
  - per anchor: present in snippet? present in full file? every line number in the full file,
    and whether those lines fall inside or outside the snippet range
  - df over the 50 candidates and the resulting weight

Plus a corpus-wide check of the 604 regex-fallback snippets: how many NAME tokens the fallback
would miss relative to tokenize over the same line range.
"""
from __future__ import annotations

import gc
import io
import json
import math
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

import importlib.util

import memguard
from curaloc import Repository
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "sel103", ROOT / "scripts/2026-11-22-selective-evidence.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)

RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/103-anchor-attribution/20261122-attribution42"
SLOTS = 50

TARGETS = [
    "django__django-11630", "django__django-12184", "django__django-16400",
    "django__django-16816", "matplotlib__matplotlib-25332",
    "sphinx-doc__sphinx-8474", "sympy__sympy-13895",
]


def name_positions(text):
    """Line numbers where each NAME token occurs, via tokenize; empty on failure."""
    out = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.NAME:
                out.setdefault(tok.string, []).append(tok.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None, False
    return out, True


def fallback_positions(text):
    """Same, but with the regex fallback used when tokenize fails."""
    stripped = re.sub(r"#[^\n]*", "", text)
    stripped = re.sub(r'"""(?:[\s\S]*?)"""', "", stripped)
    stripped = re.sub(r"'''(?:[\s\S]*?)'''", "", stripped)
    stripped = re.sub(r'"[^"\n]*"', "", stripped)
    stripped = re.sub(r"'[^'\n]*'", "", stripped)
    out = {}
    for ln, line in enumerate(stripped.splitlines(), 1):
        for name in sel.IDENT.findall(line):
            out.setdefault(name, []).append(ln)
    return out


def main():
    memguard.watch(2400)
    pre = json.loads((ROOT / "runs/s2-recovery/102-selective-evidence/20261122-precheck42/precheck.json")
                     .read_text(encoding="utf-8"))
    pre_by = {r["iid"]: r for r in pre["detail"]}

    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e

    report = {"tasks": [], "fallback_audit": {}}
    with sqlite3.connect(PATHS.db, uri=True) as db:
        for n, iid in enumerate(sorted(entries), 1):
            entry = entries[iid]
            snap = entry["snapshot_id"]
            repo_name, commit = db.execute(
                "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(db, snap, repo_name, commit)
            try:
                anchors = sorted(sel.issue_anchors(entry["issue"]))
                gold = set(entry["gold_targets"])
                paths = [t["path"] for t in entry["table"]]
                snippets = {c["path"]: c for c in entry["candidates"] if "source" in c}

                # df and weight over snippets, exactly as 102 scored them
                snip_names = {}
                for p, c in snippets.items():
                    got, _ = sel.code_names(c["source"])
                    snip_names[p] = got
                df = {a: sum(1 for g in snip_names.values() if a in g) for a in anchors}
                weight = {a: round(math.log((SLOTS + 1) / (1 + df[a])), 4) for a in anchors}

                if iid in TARGETS:
                    g = next(iter(sorted(gold)))
                    snip = snippets.get(g)
                    full_pos, tok_ok = name_positions(repo.source[g])
                    full_pos = full_pos or fallback_positions(repo.source[g])
                    snip_lo = snip_hi = None
                    if snip:
                        snip_lo, snip_hi = (int(x) for x in snip["lines"].split("-"))
                    per_anchor = []
                    for a in anchors:
                        in_snip = bool(snip and a in snip_names.get(g, set()))
                        lines = full_pos.get(a, [])
                        inside = [x for x in lines if snip_lo and snip_lo <= x <= snip_hi]
                        outside = [x for x in lines if x not in inside]
                        per_anchor.append({
                            "anchor": a, "df": df[a], "weight": weight[a],
                            "in_snippet": in_snip,
                            "full_file_lines": lines,
                            "inside_window": inside,
                            "outside_window": outside[:12],
                            "n_candidates": sum(1 for v in snip_names.values() if a in v),
                        })
                    report["tasks"].append({
                        "iid": iid,
                        "gold": g,
                        "gold_slot": pre_by[iid]["target_slot"],
                        "a_hit": pre_by[iid]["a_hit"],
                        "n_anchors": len(anchors),
                        "anchors": anchors,
                        "target_snippet": None if not snip else {
                            "function": snip["function"], "lines": snip["lines"],
                            "tokens": snip["tokens"], "whole": snip["whole"],
                            "tokenize_ok": snip_names and (g in snip_names),
                            "file_lines": len(repo.source[g].splitlines()),
                            "target_tokenize_ok": tok_ok,
                        },
                        "per_anchor": per_anchor,
                        "anchors_inside_window": sum(1 for x in per_anchor if x["in_snippet"]),
                        "anchors_outside_window_only": sum(
                            1 for x in per_anchor
                            if not x["in_snippet"] and x["outside_window"]),
                        "anchors_absent_from_file": sum(
                            1 for x in per_anchor if not x["full_file_lines"]),
                    })

                # corpus-wide fallback audit: which snippets needed the regex path, and how
                # many NAME tokens it misses relative to tokenize over the same lines
                for p, c in snippets.items():
                    text = repo.source.get(p)
                    if text is None:
                        continue
                    got, used_fallback = sel.code_names(c["source"])
                    if not used_fallback:
                        continue
                    lo, hi = (int(x) for x in c["lines"].split("-"))
                    region = "\n".join(text.splitlines()[lo - 1:hi])
                    tok_pos, ok = name_positions(region)
                    audit = report["fallback_audit"].setdefault(
                        iid, {"fallback_snippets": 0, "tok_ok": 0, "tok_fail": 0,
                              "names_missed_total": 0, "examples": []})
                    audit["fallback_snippets"] += 1
                    if ok:
                        audit["tok_ok"] += 1
                        missed = set(tok_pos) - got
                        if missed:
                            audit["names_missed_total"] += len(missed)
                            if len(audit["examples"]) < 4:
                                audit["examples"].append(
                                    {"path": p, "missed": sorted(missed)[:8]})
                    else:
                        audit["tok_fail"] += 1
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 7 == 0 or n == 42:
                print(f"  {n}/42 {iid} rss={memguard.rss_mb():.0f}MiB", flush=True)

    totals = {"fallback_snippets": 0, "tok_ok": 0, "tok_fail": 0, "names_missed_total": 0}
    for a in report["fallback_audit"].values():
        for k in totals:
            totals[k] += a[k]
    report["fallback_totals"] = totals

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "attribution.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"fallback_totals": totals,
                      "tasks": [{"iid": t["iid"], "n_anchors": t["n_anchors"],
                                 "inside": t["anchors_inside_window"],
                                 "outside_only": t["anchors_outside_window_only"],
                                 "absent": t["anchors_absent_from_file"]}
                                for t in report["tasks"]]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    main()
