"""066 zero-call: how to rank the resolved callee-candidate set inside a 5-read budget.

v3 resolved 10/42 gold targets into the callee candidate set, but the counts-based
ordering only put 2 of them in the top 5. This script reuses the SAME resolved
candidate sets and tests ordering rules only - no new resolution, no model calls.

Arm families (all purely mechanical, issue text only where stated):
  count        number of resolved calls pointing at the file (v3 baseline)
  count_desc_cost   count / estimated file size
  issue_bm25   issue-text BM25 restricted to the candidate set
  issue_ident  candidate filename tokens appearing in the issue text
  count_issue  count first, issue_bm25 as tiebreak
  ident_count  ident first, count as tiebreak
  dist         import distance from seeds, nearest first, then count

Gold is used only for scoring. Candidate construction never reads gold.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict, deque
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("coverage066", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
from curaloc import call_names

prep_spec = importlib.util.spec_from_file_location(
    "prep065", ROOT / "scripts/2026-11-19-model-symbol-jump-prepare-v3.py")
prep = importlib.util.module_from_spec(prep_spec)
prep_spec.loader.exec_module(prep)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
BASE = ROOT / "runs/s2-recovery/066-candidate-ranking"
KS = (5, 10, 20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10])
                    and iid in snapshots and iid in issues)
    if args.limit:
        missed = missed[:args.limit]
    out = BASE / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target_path = out / "rows.jsonl"
    started, peak = time.monotonic(), memguard.rss_mb()
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for number, iid in enumerate(missed, 1):
            original = frozen[iid]
            seeds = list(original["files"][:10])
            gold = list(dict.fromkeys(original["gold_files"]))
            target = [g for g in gold if g not in set(seeds)]
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                modules = prep.module_index(repo.source)
                seed_paths = [p for p in seeds if p in allowed]
                seed_set = set(seed_paths)
                counts, from_seeds = Counter(), defaultdict(set)
                for p in seed_paths:
                    bound = prep.name_targets(p, repo.source[p], modules)
                    for sid in repo.by_file.get(p, []):
                        node = prep._node_for(repo, p, sid)
                        if node is None:
                            continue
                        for name in call_names(node):
                            tp = prep.resolve_callee(repo, name, bound, seed_set)
                            if tp is None:
                                continue
                            counts[tp] += 1
                            from_seeds[tp].add(p)
                cands = [p for p in counts if p in repo.source]
                # import distance from seeds, for the dist arm
                dist = dict.fromkeys(seed_set, 0)
                pending = deque(seed_set)
                while pending:
                    q = pending.popleft()
                    if dist[q] >= 3:
                        continue
                    for r2 in repo.file_imports[q] & allowed:
                        if r2 not in dist:
                            dist[r2] = dist[q] + 1
                            pending.append(r2)
                ident = Counter(terms)
                def ident_hits(p):
                    stem = p.rsplit("/", 1)[-1].removesuffix(".py")
                    if stem == "__init__":
                        pieces = p.removesuffix("/__init__.py").split("/")
                        stem = pieces[-1] if pieces else ""
                    return sum(1 for x in {stem} | set(stem.split("_")) if len(x) > 2 and x in ident)
                bm25 = coverage.BM25(
                    [Counter(coverage.tokenize_text(repo.source[p])) for p in cands],
                    [max(1, len(coverage.tokenize_text(repo.source[p]))) for p in cands]) if cands else None
                content = dict(zip(cands, bm25.score_query(terms))) if bm25 else {}
                size = {p: max(1, len(repo.source[p].splitlines())) for p in cands}
                def order(key):
                    return sorted(cands, key=lambda p: (key(p), p))
                orderings = {
                    "count": order(lambda p: -counts[p]),
                    "count_div_size": order(lambda p: -(counts[p] / size[p])),
                    "issue_bm25": order(lambda p: -content.get(p, 0.0)),
                    "issue_ident": order(lambda p: -ident_hits(p)),
                    "count_issue": order(lambda p: (-counts[p], -content.get(p, 0.0))),
                    "ident_count": order(lambda p: (-ident_hits(p), -counts[p])),
                    "seed_spread": order(lambda p: (-len(from_seeds[p]), -counts[p])),
                    "dist_then_count": order(lambda p: (dist.get(p) is None, dist.get(p) or 99, -counts[p])),
                }
                arms = {}
                for arm, seq in orderings.items():
                    pos = {p: i + 1 for i, p in enumerate(seq)}
                    arms[arm] = {"gold_ranks": {t: pos.get(t) for t in target},
                                 "hit_at": {str(k): sum(1 for t in target if pos.get(t) and pos[t] <= k)
                                            for k in KS}}
                rows.append({"iid": iid, "candidate_files": len(cands), "gold_targets": target,
                             "arms": arms})
                with target_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"iid": iid, "candidate_files": len(cands),
                                             "gold_targets": target, "arms": arms},
                                            ensure_ascii=False) + "\n")
                    stream.flush()
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 7 == 0 or number == len(missed):
                print(f"{number}/{len(missed)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    arms = list(rows[0]["arms"]) if rows else []
    summary = {"tasks": len(rows),
               "gold_targets": sum(len(r["gold_targets"]) for r in rows),
               "targets_in_candidate_set": sum(1 for r in rows for t in r["gold_targets"]
                                               if r["arms"]["count"]["gold_ranks"].get(t)),
               "candidate_files": {"median": statistics.median([r["candidate_files"] for r in rows]),
                                   "p90": sorted(r["candidate_files"] for r in rows)[int(0.9 * (len(rows) - 1))],
                                   "max": max(r["candidate_files"] for r in rows)},
               "arms": {}, "elapsed_s": round(time.monotonic() - started, 1),
               "peak_rss_mb": round(peak, 1)}
    for arm in arms:
        summary["arms"][arm] = {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in rows) for k in KS}
        ranks = [v for r in rows for v in r["arms"][arm]["gold_ranks"].values() if v]
        summary["arms"][arm]["median_rank"] = statistics.median(ranks) if ranks else None
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()