"""072 zero-call: exact identifier references inside concrete test functions.

070 showed the test channel reaches 36/42 targets but ranks worse than S1 order, because its
filter (test source shares >=3 tokens with the issue) admits a median 322 of 636 test files.
The failure is the judgement rule, not the channel.

This replaces the rule: instead of a word-frequency threshold, require an AST-level reference
to an identifier that the issue names, inside a concrete test function, and bind that
reference to a non-test implementation file through the test file's imports.

Frozen rules (fixed before looking at any target, no gold used to build them):
  R1 issue identifiers = code spans (backticks and fences) plus "code-shaped" tokens anywhere
     in the statement: snake_case, ALL_CAPS, CamelCase, camelCase, or a name immediately
     followed by "(" / "[" / ".attribute". Prose words are excluded by a stoplist.
     Measured coverage of this rule alone: 40/42 tasks yield >=1 identifier, median 15.5.
  R2 a reference counts only if an ast.Name / ast.Attribute node inside a function carries
     that identifier as its last path segment (so comments and string literals never count).
  R3 the reference binds to a file only through the test file's own imports
     (module_index + Repository.import_names), never by name alone.
  R4 the target must be in the 290 pool; gold scores only.

Readings mirror 070 so the two are directly comparable: per-task candidate size, target
coverage, hit@k under the S1 base order, and the evidence chain for each accepted edge.

No model calls.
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

spec = importlib.util.spec_from_file_location("cov072", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/072-exact-identifier/20261120-pool290"
POOL = 290
KS = (5, 10, 20, 50)

# R1: identifiers the issue writes as code, whether in a span or bare but code-shaped.
CODE_SPAN = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
PROSE = frozenset("""
the and for with from this that these those you your our not but are was were will would
should could can may might must have has had been being does did doing what when where which
who whom why how all any both each few more most other some such only own same than too very
just also into over under about after before again further then once here there
""".split())
CALL_SHAPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?=[(\[]|\.[A-Za-z_])")
SNAKE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+")
CAPS = re.compile(r"[A-Z][A-Z0-9]+")
PASCAL = re.compile(r"[A-Z][a-z]+(?:[A-Z][a-z0-9]*)+")
CAMEL = re.compile(r"[a-z]+(?:[A-Z][a-z0-9]*)+")


def code_shaped(token):
    if len(token) < 3 or token.lower() in PROSE:
        return False
    return bool(SNAKE.fullmatch(token) or CAPS.fullmatch(token) or PASCAL.fullmatch(token)
                or CAMEL.fullmatch(token))


def issue_identifiers(text):
    """R1: identifiers the author writes as code, not ordinary prose words."""
    spans = [match.group(1) for match in FENCE.finditer(text)]
    stripped = FENCE.sub(" ", text)
    spans += CODE_SPAN.findall(stripped)
    found = set()
    for span in spans:
        found |= {token for token in IDENT.findall(span) if len(token) >= 3 and token.lower() not in PROSE}
    # bare but code-shaped: a real identifier does not need backticks to be one
    found |= {token for token in CALL_SHAPE.findall(stripped) if code_shaped(token)}
    found |= {token for token in IDENT.findall(stripped) if code_shaped(token)}
    return found


def module_index(paths):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def test_references(path, source):
    """R2: identifier -> [(function, lineno)] for every AST reference inside a function.

    Also returns the test file's import statements as resolved dotted names, so R3 can bind
    a reference to a file through the import that makes the name visible.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}, []

    def dotted(node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
            return list(reversed(parts))
        return parts

    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    imports = []
    for node in ast.walk(tree):
        imports += list(Repository.import_names(node, package))
    refs = defaultdict(list)
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(func):
            if isinstance(node, (ast.Name, ast.Attribute)):
                parts = dotted(node)
                if parts:
                    refs[parts[-1]].append((func.name, node.lineno))
    return refs, imports


def bound_files(path, imports, modules):
    """R3: which non-test files this test file's imports resolve to, never by bare name."""
    found = set()
    for name in imports:
        for target in (modules.get(name, set()) - {path}):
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
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(four + [coverage.analysis.clean(singles[iid]["files"])])
            seeds = frozen[iid]["files"][:10]
            pool = [p for p in ranking[len(seeds):len(seeds) + POOL]]
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                pool = [p for p in pool if p in allowed]
                idents = issue_identifiers(issues[iid]["problem_statement"])
                modules = module_index(repo.source)
                votes = Counter()
                evidence = []
                tests_scanned = tests_referencing = 0
                referenced_any = 0
                for path, source in repo.source.items():
                    if not coverage._is_test_path(path):
                        continue
                    tests_scanned += 1
                    refs, imports = test_references(path, source)
                    hits = idents & set(refs)
                    if not hits:
                        continue
                    tests_referencing += 1
                    files = bound_files(path, imports, modules)
                    referenced_any += len(files)
                    for target_path in files:
                        if target_path not in set(pool):
                            continue
                        votes[target_path] += 1
                        if len(evidence) < 40:
                            name, line = refs[sorted(hits)[0]][0]
                            evidence.append({"file": target_path, "test": path,
                                             "function": name, "line": line,
                                             "identifier": sorted(hits)[0]})
                order = sorted(pool, key=lambda p: (-votes[p], pool.index(p)))
                pos = {p: i + 1 for i, p in enumerate(order)}
                arms = {"exact_ident": {"gold_ranks": {t: pos.get(t) for t in target},
                                        "hit_at": {str(k): sum(1 for t in target
                                                               if pos.get(t) and pos[t] <= k)
                                                   for k in KS}}}
                rows.append({"iid": iid, "pool": len(pool), "gold_targets": target,
                             "issue_identifiers": len(idents),
                             "tests_scanned": tests_scanned,
                             "tests_referencing": tests_referencing,
                             "pool_files_with_reference": sum(1 for p in pool if votes[p] > 0),
                             "target_votes": {t: votes.get(t, 0) for t in target},
                             "evidence": evidence,
                             "arms": arms})
                with rows_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            del stats, four
            gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} idents={len(idents)} "
                      f"refs={tests_referencing}/{tests_scanned} "
                      f"files={sum(1 for p in pool if votes[p] > 0)} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    arm = "exact_ident"
    covered = sum(1 for r in rows for t in r["gold_targets"] if r["target_votes"].get(t))
    summary = {"tasks": len(rows), "pool": POOL,
               "targets": sum(len(r["gold_targets"]) for r in rows),
               "target_with_reference": covered,
               "pool_files_with_reference_median": statistics.median(
                   [r["pool_files_with_reference"] for r in rows]),
               "tests_referencing_median": statistics.median([r["tests_referencing"] for r in rows]),
               "issue_identifiers_median": statistics.median([r["issue_identifiers"] for r in rows]),
               "arms": {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in rows) for k in KS},
               "details": rows}
    ranks = [v for r in rows for v in r["arms"][arm]["gold_ranks"].values() if v]
    summary["arms"]["median_rank"] = statistics.median(ranks) if ranks else None
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

