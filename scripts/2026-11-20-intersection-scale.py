"""071 zero-call: does the symbol x test-import intersection actually compress the pool?

069 and 070 each reached most targets (38/42 and 36/42) but neither outranked S1 order,
because both signals fire on most of the 290 pool files. Their intersection covers 33/42
targets (recomputed from existing per-task results). What is unknown is the price of that
33: how many candidates remain per task once both signals must fire.

This measures, on the 42 S1-missed targets and the 290-file pool:
  - per-task intersection size (membership = symbol_name hit > 0 AND mentioning-test import > 0)
  - coverage of the target at full intersection size
  - coverage when the intersection is truncated to 20 / 40 / 60 files (S1 order inside)
  - the same budget spent by plain S1 continuation (control)

Matching definitions are frozen to 069 and 070 verbatim. Gold scores only. No model calls.
Per-file membership is persisted for every pool file so the intersection can be recomputed
without rebuilding snapshots.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import gc
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov071", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290"
POOL = 290
BUDGETS = (20, 40, 60)


def split_ident(name):
    """069 verbatim: apter_poly / LazySettings -> lowercase word tokens."""
    parts = re.split(r"[_.]", name)
    words = []
    for p in parts:
        words += [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|\d+", p) if len(w) > 2]
    return set(words)


def module_index(paths):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def test_imports(path, source, modules):
    """070 verbatim: non-test files directly imported by this test file."""
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    found = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return found
    for node in ast.walk(tree):
        for name in Repository.import_names(node, package):
            targets = modules.get(name, set()) - {path}
            if len(targets) == 1:
                target = next(iter(targets))
                if not coverage._is_test_path(target):
                    found.add(target)
    return found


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
    rows_file = OUT / "rows.jsonl"
    done = {}
    if rows_file.exists():
        for row in coverage.read_rows(rows_file):
            done[row["iid"]] = row
        print(f"resume: {len(done)} tasks already done", flush=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(OUT / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(missed, 1):
            if iid in done:
                rows.append(done[iid])
                continue
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            term_set = set(terms)
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            pool = [p for p in ranking[len(seeds):len(seeds) + POOL]]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                pool = [p for p in pool if p in allowed]
                # --- 069 membership: symbol-name word overlap -------------------------
                sym_hits = {}
                for p in pool:
                    words = set()
                    for sid in repo.by_file.get(p, []):
                        words |= split_ident(repo.symbols[sid].name.rsplit(".", 1)[-1])
                    sym_hits[p] = len(words & term_set)
                # --- 070 membership: imported by an issue-mentioning test -------------
                modules = module_index(repo.source)
                mention = Counter()
                for p, src in repo.source.items():
                    if not coverage._is_test_path(p):
                        continue
                    if len(set(coverage.tokenize_text(src)) & term_set) < 3:
                        continue
                    for q in test_imports(p, src, modules):
                        mention[q] += 1
                members = {p: {"symbol": sym_hits[p] > 0,
                               "test": mention.get(p, 0) > 0} for p in pool}
                inter = [p for p in pool if members[p]["symbol"] and members[p]["test"]]
                # --- readings ---------------------------------------------------------
                pos_global = {p: i + 1 for i, p in enumerate(pool)}
                pos_inter = {p: i + 1 for i, p in enumerate(inter)}
                def hits(seq, targets):
                    s = set(seq)
                    return sum(1 for t in targets if t in s)
                budget = {}
                for b in BUDGETS:
                    budget[str(b)] = {
                        "intersection": hits(inter[:b], target),
                        "s1_prefix": hits(pool[:b], target),
                        # same size as the intersection truncation, spent on S1 continuation
                        "s1_same_size": hits(pool[:min(b, len(inter))], target),
                    }
                # adaptive: the whole intersection when it is smaller than 60
                budget["adaptive60"] = {
                    "intersection": hits(inter[:min(len(inter), 60)], target),
                    "s1_same_size": hits(pool[:min(len(inter), 60)], target),
                }
                rows.append({
                    "iid": iid, "pool": len(pool), "gold_targets": target,
                    "intersection_size": len(inter),
                    "symbol_only": sum(1 for p in pool if members[p]["symbol"] and not members[p]["test"]),
                    "test_only": sum(1 for p in pool if members[p]["test"] and not members[p]["symbol"]),
                    "target_member": {t: members.get(t) for t in target},
                    "target_rank_in_intersection": {t: pos_inter.get(t) for t in target},
                    "target_rank_in_pool": {t: pos_global.get(t) for t in target},
                    "budget": budget,
                    "members": members,
                })
                with rows_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            del stats, four
            gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} pool={len(pool)} inter={len(inter)} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    sizes = [r["intersection_size"] for r in rows]
    targets = sum(len(r["gold_targets"]) for r in rows)
    in_inter = sum(1 for r in rows for t in r["gold_targets"]
                   if (r["target_member"].get(t) or {}).get("symbol")
                   and (r["target_member"].get(t) or {}).get("test"))
    summary = {
        "tasks": len(rows), "pool": POOL, "targets": targets,
        "intersection_size": {"median": statistics.median(sizes), "min": min(sizes), "max": max(sizes),
                              "p10": sorted(sizes)[max(0, int(0.1 * (len(sizes) - 1)))],
                              "p90": sorted(sizes)[min(len(sizes) - 1, int(0.9 * (len(sizes) - 1)))]},
        "target_in_intersection": in_inter,
        "arms": {}, "details": rows,
    }
    for key in ("intersection", "s1_prefix", "s1_same_size"):
        summary["arms"][key] = {str(b): sum(r["budget"][str(b)][key] for r in rows) for b in BUDGETS}
        if key != "s1_prefix":
            summary["arms"][key]["adaptive60"] = sum(r["budget"]["adaptive60"][key] for r in rows)
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()