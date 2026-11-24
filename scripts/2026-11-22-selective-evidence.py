"""102 zero-call precheck: can 8 files of evidence reach the targets that paths miss?

Design section 4.39. No API calls. This decides only whether the selective-evidence design is
worth paying for; the补漏 gain itself is left to an independent comparison.

Reuses 100's frozen 50-candidate table (paths and order) and its stored snippets. Nothing is
re-extracted: each candidate already carries {path, function, lines, source, tokens} or path only.

Frozen rules (declared before any number is read):

  Anchor extraction  identifiers taken only from fenced code, inline code spans and traceback
                     "in NAME" clauses in the issue. Minimum length 3, original spelling,
                     Python keywords excluded. Prose identifiers do not count.
  Code confirmation  an identifier counts for a file only when it appears in that candidate's
                     snippet as a code token: tokenize NAME tokens, so comments, docstrings and
                     string literals do not count. If the snippet cannot be tokenized, fall back
                     to a comment/string-stripping regex and count the file as a fallback.
  Weight             log(51 / (1 + df)) where df = number of the 50 candidate snippets that
                     carry that identifier as a code token. Each identifier counts once per file.
  Selection          candidates with score > 0, sorted by (score desc, table order); at most 8.
                     Zero-score candidates show path only, and all 50 paths stay in the prompt.
  Budget             per task, snippet source <= 1024 tokens AND serialised prompt growth
                     <= 1500 tokens. Over budget, remove the lowest-scoring snippet first, ties by
                     later table position.
  Control            equal quota: the first N candidates in S1 order that have snippets, where N
                     is the treatment count. Same budget cap, removing from the end of that order.

Read-only against runs/s2-recovery/100-short-source/20261122-source42/.
"""
from __future__ import annotations

import io
import json
import keyword
import math
import re
import statistics
import textwrap
import tokenize
from pathlib import Path

import tiktoken

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/100-short-source/20261122-source42"
OUT = ROOT / "runs/s2-recovery/102-selective-evidence/20261122-precheck42"
ENCODING = tiktoken.get_encoding("o200k_base")

SLOTS = 50
MAX_FILES = 8
SNIPPET_TOKEN_CAP = 1024
PROMPT_GROWTH_CAP = 1500
MIN_ANCHOR_LEN = 3

FENCE = re.compile(r"```[a-zA-Z0-9_+-]*\r?\n(.*?)```", re.S)
INLINE = re.compile(r"`([^`\n]+)`")
TB_IN = re.compile(r'File "[^"]*", line \d+, in ([A-Za-z_][A-Za-z0-9_.]*)')
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
KW = set(keyword.kwlist) | {"True", "False", "None", "self", "cls"}


def tokens(text):
    return len(ENCODING.encode_ordinary(text))


def issue_anchors(issue):
    """Identifiers from code fences, inline code and traceback frames only.

    Issue text in this corpus uses CRLF, so newlines are normalised before matching; without
    that the fence regex silently matches nothing and every task looks anchor-free.
    """
    text = issue.replace("\r\n", "\n").replace("\r", "\n")
    chunks = FENCE.findall(text) + INLINE.findall(text) + TB_IN.findall(text)
    anchors = set()
    for chunk in chunks:
        for name in IDENT.findall(chunk):
            if len(name) < MIN_ANCHOR_LEN or name in KW:
                continue
            anchors.add(name)
    return anchors


def code_names(snippet):
    """Code identifiers in a snippet; comments, docstrings and strings are excluded.

    Returns (names, used_fallback).
    """
    text = textwrap.dedent(snippet)
    try:
        names = {tok.string for tok in tokenize.generate_tokens(io.StringIO(text).readline)
                 if tok.type == tokenize.NAME}
        return names, False
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    stripped = re.sub(r"#[^\n]*", "", text)
    stripped = re.sub(r'"""(?:[\s\S]*?)"""', "", stripped)
    stripped = re.sub(r"'''(?:[\s\S]*?)'''", "", stripped)
    stripped = re.sub(r'"[^"\n]*"', "", stripped)
    stripped = re.sub(r"'[^'\n]*'", "", stripped)
    return set(IDENT.findall(stripped)), True


INSTRUCTION = (
    "You are looking at a fixed list of 50 candidate files from a Python repository. "
    "These candidates are what a retrieval stage proposed next; the issue is unresolved.\n"
    "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
    "Use the exact path strings from the candidate list.\n"
    "Candidates are given in ranking order; position is a weak prior, not evidence.\n"
    "Reply with one JSON object only: "
    "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
)


def prompt_paths(issue, table):
    return INSTRUCTION + json.dumps(
        {"issue": issue, "candidates": [t["path"] for t in table]}, ensure_ascii=False)


def prompt_evidence(issue, table, evidence):
    """Evidence keyed by path; candidates keep table order and all 50 stay present."""
    payload = []
    for t in table:
        ev = evidence.get(t["path"])
        if ev is None:
            payload.append(t["path"])
        else:
            payload.append({"path": t["path"], "function": ev["function"],
                            "lines": ev["lines"], "source": ev["source"]})
    return INSTRUCTION + json.dumps({"issue": issue, "candidates": payload},
                                    ensure_ascii=False)


def score_task(entry):
    """Return per-candidate scores and the diagnostic counters for one task."""
    issue = entry["issue"]
    anchors = issue_anchors(issue)
    snippets = {c["path"]: c for c in entry["candidates"] if "source" in c}
    names, fallback = {}, 0
    for path, c in snippets.items():
        got, fb = code_names(c["source"])
        names[path] = got
        fallback += int(fb)

    # document frequency over the 50 candidate snippets
    df = {a: sum(1 for got in names.values() if a in got) for a in anchors}
    weight = {a: math.log(51 / (1 + df[a])) for a in anchors}

    scores = {}
    hits = {}
    for path, got in names.items():
        matched = sorted(a for a in anchors if a in got)
        hits[path] = matched
        scores[path] = sum(weight[a] for a in matched)
    return {"anchors": sorted(anchors), "df": df, "scores": scores, "hits": hits,
            "snippets": snippets, "fallback": fallback}


def select(scores, table, snippets, cap_files, cap_tokens):
    """Treatment: highest score first, table order breaks ties, budget trims lowest score."""
    order = {t["path"]: i for i, t in enumerate(table)}
    ranked = sorted((p for p in snippets if scores.get(p, 0) > 0),
                    key=lambda p: (-scores[p], order[p]))
    chosen = ranked[:cap_files]
    while chosen and sum(tokens(snippets[p]["source"]) for p in chosen) > cap_tokens:
        chosen.pop()          # lowest score goes first because ranked is score-descending
    return chosen


def select_control(table, snippets, quota, cap_tokens):
    """Control: equal quota taken in S1 order; budget trims from the end of that order."""
    chosen = [t["path"] for t in table if t["path"] in snippets][:quota]
    while chosen and sum(tokens(snippets[p]["source"]) for p in chosen) > cap_tokens:
        chosen.pop()
    return chosen


def main():
    entries = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        entries[e["iid"]] = e
    board100 = json.loads((RUN / "board.json").read_text(encoding="utf-8"))
    by = {(d["iid"], d["arm"]): d for d in board100["detail"]}

    rows = []
    for iid in sorted(entries):
        entry = entries[iid]
        table = entry["table"]
        gold = set(entry["gold_targets"])
        sc = score_task(entry)
        snippets = sc["snippets"]

        treat = select(sc["scores"], table, snippets, MAX_FILES, SNIPPET_TOKEN_CAP)
        # enforce the serialised-growth cap as well
        def growth(paths):
            ev = {p: snippets[p] for p in paths}
            return tokens(prompt_evidence(entry["issue"], table, ev)) - \
                tokens(prompt_paths(entry["issue"], table))
        while treat and (sum(tokens(snippets[p]["source"]) for p in treat) > SNIPPET_TOKEN_CAP
                         or growth(treat) > PROMPT_GROWTH_CAP):
            treat.pop()

        ctrl = select_control(table, snippets, len(treat), SNIPPET_TOKEN_CAP)
        while ctrl and growth(ctrl) > PROMPT_GROWTH_CAP:
            ctrl.pop()

        treat_gold = [g for g in gold if g in treat]
        ctrl_gold = [g for g in gold if g in ctrl]
        rows.append({
            "iid": iid,
            "target_in_table": bool(gold & {t["path"] for t in table}),
            "a_hit": by[(iid, "paths")]["hit"],
            "anchors": sc["anchors"],
            "n_anchors": len(sc["anchors"]),
            "n_scored": sum(1 for s in sc["scores"].values() if s > 0),
            "fallback_snippets": sc["fallback"],
            "treat_files": treat,
            "treat_count": len(treat),
            "treat_gold": treat_gold,
            "treat_source_tokens": sum(tokens(snippets[p]["source"]) for p in treat),
            "treat_growth": growth(treat),
            "ctrl_files": ctrl,
            "ctrl_count": len(ctrl),
            "ctrl_gold": ctrl_gold,
            "ctrl_source_tokens": sum(tokens(snippets[p]["source"]) for p in ctrl),
            "ctrl_growth": growth(ctrl),
            "target_slot": next((t["id"] for t in table if t["path"] in gold), None),
            "gold_has_snippet": any(g in snippets for g in gold),
            "gold_score": max((sc["scores"].get(g, 0) for g in gold), default=0),
            "gold_matched_anchors": sorted(
                {a for g in gold for a in sc["hits"].get(g, [])}),
        })

    def block(sel, label):
        n = len(sel)
        return {
            "label": label, "tasks": n,
            "treat_target_exposed": sum(1 for r in sel if r["treat_gold"]),
            "ctrl_target_exposed": sum(1 for r in sel if r["ctrl_gold"]),
            "treat_with_any_evidence": sum(1 for r in sel if r["treat_count"]),
            "ctrl_with_any_evidence": sum(1 for r in sel if r["ctrl_count"]),
            "no_anchor_tasks": sum(1 for r in sel if r["n_anchors"] == 0),
            "treat_files_mean": round(statistics.mean([r["treat_count"] for r in sel]), 3) if sel else 0,
            "treat_growth_mean": round(statistics.mean([r["treat_growth"] for r in sel]), 1) if sel else 0,
            "treat_growth_max": max((r["treat_growth"] for r in sel), default=0),
            "ctrl_growth_mean": round(statistics.mean([r["ctrl_growth"] for r in sel]), 1) if sel else 0,
        }

    in_table = [r for r in rows if r["target_in_table"]]
    missed11 = [r for r in in_table if not r["a_hit"]]
    report = {
        "tasks": len(rows),
        "rule": {
            "max_files": MAX_FILES, "snippet_token_cap": SNIPPET_TOKEN_CAP,
            "prompt_growth_cap": PROMPT_GROWTH_CAP, "min_anchor_len": MIN_ANCHOR_LEN,
            "weight": "log(51 / (1 + df))",
        },
        "blocks": {
            "all42": block(rows, "all 42"),
            "in_table30": block(in_table, "target in table (30)"),
            "missed11": block(missed11, "target in table and paths missed (11)"),
        },
        "gate": {},
        "detail": rows,
    }
    b = report["blocks"]
    report["gate"] = {
        "total_exposure_at_least_equal": b["all42"]["treat_target_exposed"]
        >= b["all42"]["ctrl_target_exposed"],
        "missed11_strictly_more": b["missed11"]["treat_target_exposed"]
        > b["missed11"]["ctrl_target_exposed"],
        "budget_respected": all(r["treat_growth"] <= PROMPT_GROWTH_CAP
                                and r["treat_source_tokens"] <= SNIPPET_TOKEN_CAP for r in rows),
    }
    report["gate"]["passed"] = all(report["gate"].values())

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "precheck.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "detail"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
