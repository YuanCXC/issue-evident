"""075 zero-call: budget check for same-function skeleton vs full-body evidence.

Before spending model calls, measure whether the design is affordable and whether the two
arms can be compared without changing two things at once.

The risk this guards against: if the "full body" arm also picks a *different* function than
the skeleton arm, any gain is confounded - it could be the function choice rather than the
evidence form. So both arms must be built from the SAME function per candidate.

Frozen function-selection rule (no gold, fixed before measuring):
  F1 for each candidate file, score every function/method by issue BM25 over its own body
  F2 pick the single highest-scoring function; ties break by qualified name, then line
  F3 build two payloads from that one function:
       skeleton  = S4_calls skeleton (same helper as 065 v3 / 074)
       full_body = the function's source lines, verbatim
  F4 no truncation of the body; if it would exceed the input cap, report the task, do not trim

Readings: per-task token estimate for both arms, maximum, count over the 22,000-token cap,
count of candidates with no scorable function, and body-size distribution.

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov075", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
BM25 = coverage.BM25
memguard = coverage.memguard

prep_spec = importlib.util.spec_from_file_location(
    "prep075", ROOT / "scripts/2026-11-19-model-symbol-jump-prepare-v3.py")
prep = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(prep)
S4_CALLS = prep.S4_CALLS

d_spec = importlib.util.spec_from_file_location("dual075", ROOT / "scripts/2026-11-19-dual-branch.py")
d = importlib.util.module_from_spec(d_spec)
d_spec.loader.exec_module(d)
base = d.m

EXPERIMENT = "075-same-function-budget"
OUT = ROOT / "runs" / EXPERIMENT / "20261120-budget42"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
CANDIDATES = 50
INPUT_CAP = 22000
ARMS = ("skeleton", "full_body")


def pick_function(repo, path, terms):
    """F1+F2: highest issue-BM25 function body in this file; deterministic tie-break."""
    lines = repo.source[path].splitlines()
    bodies, meta = [], []
    for sid in repo.by_file.get(path, []):
        sym = repo.symbols[sid]
        if sym.kind not in ("function", "method"):
            continue
        text = "\n".join(lines[max(0, sym.start - 1):min(len(lines), sym.end)])
        bodies.append(text)
        meta.append((sym.name, sym.start, text))
    if not bodies:
        return None
    docs = [coverage.Counter(coverage.tokenize_text(text)) for text in bodies]
    lengths = [max(1, sum(c.values())) for c in docs]
    scores = BM25(docs, lengths).score_query(terms)
    best = max(range(len(bodies)), key=lambda i: (scores[i], meta[i][0], -meta[i][1]))
    name, start, text = meta[best]
    return {"symbol": name, "start": start, "body": text, "score": scores[best],
            "skeleton": S4_CALLS(text)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(OUT / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(missed, 1):
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                candidates = [p for p in ranking[len(seeds):len(seeds) + CANDIDATES] if p in allowed]
                chosen, empty = [], 0
                for p in candidates:
                    fun = pick_function(repo, p, terms)
                    if fun is None:
                        empty += 1
                        continue
                    chosen.append({"path": p, **fun})
                # identical composition for both arms: same function, different rendering
                skel_payload = [{"path": c["path"], "symbols": [{"symbol": c["symbol"],
                                                                "skeleton": c["skeleton"]}]}
                                for c in chosen]
                body_payload = [{"path": c["path"], "function": c["symbol"],
                                 "body": c["body"]} for c in chosen]
                prompts = {
                    "skeleton": prompt_for(issues[iid]["problem_statement"], skel_payload),
                    "full_body": prompt_for(issues[iid]["problem_statement"], body_payload),
                }
                est = {arm: base.estimate(prompts[arm]) for arm in ARMS}
                rows.append({
                    "iid": iid, "candidates": len(candidates),
                    "candidates_without_function": empty,
                    "chosen": len(chosen),
                    "body_chars_median": statistics.median([len(c["body"]) for c in chosen]) if chosen else 0,
                    "body_chars_max": max((len(c["body"]) for c in chosen), default=0),
                    "target_rank_s1": {t: (ranking.index(t) + 1) if t in ranking else None for t in target},
                    "gold_function_in_skeleton_scope": None,
                    "estimates": est,
                })
                with (OUT / "rows.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                memguard.check(2400, iid)
            finally:
                del repo
            del stats, four
            gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} cand={len(candidates)} empty={empty} "
                      f"skel={est['skeleton']} body={est['full_body']} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    skeleton = [r["estimates"]["skeleton"] for r in rows]
    body = [r["estimates"]["full_body"] for r in rows]
    summary = {
        "tasks": len(rows), "candidates": CANDIDATES, "input_cap": INPUT_CAP,
        "skeleton": {"median": statistics.median(skeleton), "max": max(skeleton),
                     "total": sum(skeleton), "over_cap": sum(1 for x in skeleton if x > INPUT_CAP)},
        "full_body": {"median": statistics.median(body), "max": max(body),
                      "total": sum(body), "over_cap": sum(1 for x in body if x > INPUT_CAP)},
        "over_cap_iids": [r["iid"] for r in rows if r["estimates"]["full_body"] > INPUT_CAP],
        "candidates_without_function_total": sum(r["candidates_without_function"] for r in rows),
        "candidates_without_function_max": max(r["candidates_without_function"] for r in rows),
        "body_chars_median_across_tasks": statistics.median([r["body_chars_median"] for r in rows]),
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


def prompt_for(issue, payload):
    instruction = (
        "You are looking at a fixed list of candidate files from a Python repository. "
        "These candidates are what a retrieval stage proposed next; the issue is unresolved.\n"
        "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
        "Use the exact path strings from the candidate list.\n"
        "Candidates are given in ranking order; position is a weak prior, not evidence.\n"
        "Reply with one JSON object only: "
        "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
    )
    return instruction + json.dumps({"issue": issue, "candidates": payload}, ensure_ascii=False)


if __name__ == "__main__":
    main()