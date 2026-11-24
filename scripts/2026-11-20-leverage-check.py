"""076 zero-call: is the A arm technical leverage or budget expansion?

The question: arm A reads the same five files as S1 continuation, so if it wins, the gain is
selection quality, not more reading. This measures the actual token cost on both sides.

  S1 continuation @5 : read S1 ranks 11..15 unchanged               -> 7/42 (known)
  arm A             : 1,533 tokens of selection, then read 5 picks  -> 18/42 (known)

Per file read cost comes from the frozen per-file token counts, so the comparison is in the
same unit the budget rules use. No model calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import importlib.util
spec = importlib.util.spec_from_file_location("cov076", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
E074 = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
OUT = ROOT / "runs/s2-recovery/076-leverage-check/20261120-cost42"


def main():
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    picks = {r["iid"]: r for r in
             (json.loads(p) for p in [(E074 / "rows.jsonl").read_text(encoding="utf-8")]
              for p in p.splitlines() if p.strip())}
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(OUT / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(missed, 1):
            paths, counters, lengths, names = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(paths, counters, lengths, names, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            tokens = {p: lengths[i] for i, p in enumerate(paths)}
            seeds = frozen[iid]["files"][:10]
            cont5 = ranking[len(seeds):len(seeds) + 5]
            entry = picks.get(iid, {}).get("arms", {}).get("paths", {}).get("picks", [])
            rows.append({
                "iid": iid,
                "s1_continuation_tokens": sum(tokens.get(p, 0) for p in cont5),
                "armA_read_tokens": sum(tokens.get(p, 0) for p in entry),
                "armA_selection_tokens": 0,  # filled from the ledger below
                "armA_hit": bool(picks.get(iid, {}).get("arms", {}).get("paths", {}).get("hit")),
                "files_read": 5,
            })
            if n == 1 or n % 10 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} rss={memguard.rss_mb():.0f}MiB", flush=True)
    # selection cost per task from the request ledger
    ledger = [json.loads(p) for p in
              (E074 / "requests.jsonl").read_text(encoding="utf-8").splitlines() if p.strip()]
    for row in rows:
        mine = [r for r in ledger
                if r["iid"] == row["iid"] and str(r["stage"]).endswith("paths")]
        row["armA_selection_tokens"] = sum((r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0)
                                           for r in mine)
    cont = [r["s1_continuation_tokens"] for r in rows]
    read = [r["armA_read_tokens"] for r in rows]
    sel = [r["armA_selection_tokens"] for r in rows]
    summary = {
        "tasks": len(rows),
        "files_read_both_arms": 5,
        "s1_continuation": {"tokens_median": statistics.median(cont), "tokens_total": sum(cont),
                            "hits": 7},
        "armA": {"read_tokens_median": statistics.median(read), "read_tokens_total": sum(read),
                 "selection_tokens_median": statistics.median(sel), "selection_tokens_total": sum(sel),
                 "total_tokens_total": sum(read) + sum(sel), "hits": 18},
        "marginal": {"selection_tokens_total": sum(sel),
                     "selection_as_share_of_read": round(sum(sel) / max(1, sum(read)), 3),
                     "extra_hits": 11,
                     "tokens_per_extra_hit": round(sum(sel) / 11, 0) if sum(sel) else None},
        "details": rows,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()