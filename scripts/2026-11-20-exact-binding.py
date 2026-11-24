"""073 zero-call: exact identifier references with real import binding.

072 voted for every pool module a test file imports once any identifier matched, so a single
`MEDIA_URL` hit handed votes to eight unrelated django modules. The audit confirmed the bug
(296 of 388 contributing tests voted for more than one file) and produced a synthetic
counterexample. That means 072 does NOT test the intended channel.

This rebuilds the binding:

  B1 each test file gets a binding table from its own import statements:
       import a.b.c            -> root "a"      bound to module "a"
       import a.b.c as x       -> root "x"      bound to module "a.b.c"
       from a.b import c       -> root "c"      bound to "a.b.c"
       from . import c         -> root "c"      bound to the resolved relative module
  B2 a reference votes only through the import that actually makes the identifier visible:
       `settings.MEDIA_URL`  root "settings" -> module "django.conf" -> django/conf/__init__.py
       `wanted()`            root "wanted"   -> "a.b.wanted", stripped to "a.b" if no module
     The identifier must be the last segment of the reference; the root must be imported.
  B3 resolution tries the full dotted path, then strips trailing segments until a module in
     the index matches. Only that file (or those files, if the module maps to several) is
     voted for. An identifier referenced without any import binding scores nothing.

A synthetic regression check runs first and must pass before any task is measured.

Gold scores only. No model calls.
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

spec = importlib.util.spec_from_file_location("cov073", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/073-exact-binding/20261120-pool290"
POOL = 290
KS = (5, 10, 20, 50)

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
    """R1 frozen from 072: code spans plus code-shaped tokens, never plain prose."""
    spans = [match.group(1) for match in FENCE.finditer(text)]
    stripped = FENCE.sub(" ", text)
    spans += CODE_SPAN.findall(stripped)
    found = set()
    for span in spans:
        found |= {token for token in IDENT.findall(span) if len(token) >= 3 and token.lower() not in PROSE}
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


def package_of(path):
    if path.endswith("/__init__.py"):
        return Repository.module(path)
    return Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""


def bindings(tree, path):
    """B1: local name -> dotted module path, from this file's own imports only."""
    package = package_of(path)
    table = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                table[local] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = importlib.util.resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                table[local] = f"{module}.{alias.name}" if module else alias.name
    return table


def dotted_parts(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return list(reversed(parts))
    return []


def resolve_module(dotted, modules):
    """B3: full dotted path first, then strip trailing segments until a module matches."""
    parts = dotted.split(".")
    for cut in range(len(parts), 0, -1):
        found = modules.get(".".join(parts[:cut]))
        if found:
            return found
    return set()


def test_votes(path, source, modules, identifiers):
    """B2: identifier -> set of files, only through the import that binds it."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    table = bindings(tree, path)
    votes = defaultdict(set)
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(func):
            if not isinstance(node, (ast.Name, ast.Attribute)):
                continue
            parts = dotted_parts(node)
            if not parts:
                continue
            if parts[-1] not in identifiers:
                continue
            root = parts[0]
            if root not in table:
                continue  # B3: a name with no import binding scores nothing
            bound = table[root]
            full = ".".join([bound] + parts[1:]) if len(parts) > 1 else bound
            for target in resolve_module(full, modules):
                if target != path and not coverage._is_test_path(target):
                    votes[parts[-1]].add(target)
    return votes


def self_check():
    """Synthetic regression: an unrelated import must not collect a vote."""
    modules = {"a.stuff": {"a/stuff.py"}, "b.unrelated": {"b/unrelated.py"}}
    source = (
        "from a.stuff import wanted\n"
        "from b import unrelated\n"
        "\n"
        "def test_one():\n"
        "    wanted()\n"
    )
    votes = test_votes("tests/test_x.py", source, modules, {"wanted", "unrelated"})
    assert votes.get("wanted") == {"a/stuff.py"}, votes
    assert not votes.get("unrelated"), votes
    # attribute reference binds through its receiver's import
    modules2 = {"django.conf": {"django/conf/__init__.py"}, "django.http": {"django/http/request.py"}}
    source2 = (
        "from django.conf import settings\n"
        "from django.http import request\n"
        "\n"
        "def test_two():\n"
        "    value = settings.MEDIA_URL\n"
    )
    votes2 = test_votes("tests/test_y.py", source2, modules2, {"MEDIA_URL", "SCRIPT_NAME"})
    assert votes2.get("MEDIA_URL") == {"django/conf/__init__.py"}, votes2
    # a bare name with no import in scope must not vote
    source3 = "def test_three():\n    wanted()\n"
    votes3 = test_votes("tests/test_z.py", source3, modules, {"wanted"})
    assert not votes3, votes3
    return {"synthetic_cases": 3, "status": "PASS"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    print("self-check:", json.dumps(self_check()), flush=True)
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
                pool_set = set(pool)
                idents = issue_identifiers(issues[iid]["problem_statement"])
                modules = module_index(repo.source)
                votes = Counter()
                evidence = []
                bound_votes = 0
                for path, source in repo.source.items():
                    if not coverage._is_test_path(path):
                        continue
                    per = test_votes(path, source, modules, idents)
                    for identifier, files in per.items():
                        for target_path in files:
                            bound_votes += 1
                            if target_path not in pool_set:
                                continue
                            votes[target_path] += 1
                            if len(evidence) < 40:
                                evidence.append({"file": target_path, "test": path,
                                                 "identifier": identifier})
                order = sorted(pool, key=lambda p: (-votes[p], pool.index(p)))
                pos = {p: i + 1 for i, p in enumerate(order)}
                rows.append({"iid": iid, "pool": len(pool), "gold_targets": target,
                             "issue_identifiers": len(idents),
                             "bound_votes_total": bound_votes,
                             "pool_files_with_reference": sum(1 for p in pool if votes[p] > 0),
                             "target_votes": {t: votes.get(t, 0) for t in target},
                             "evidence": evidence,
                             "arms": {"exact_bind": {"gold_ranks": {t: pos.get(t) for t in target},
                                                     "hit_at": {str(k): sum(1 for t in target
                                                                            if pos.get(t) and pos[t] <= k)
                                                                for k in KS}}}})
                with rows_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            del stats, four
            gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                print(f"{n}/{len(missed)} {iid} idents={len(idents)} bound={bound_votes} "
                      f"files={sum(1 for p in pool if votes[p] > 0)} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)
    arm = "exact_bind"
    summary = {"tasks": len(rows), "pool": POOL,
               "targets": sum(len(r["gold_targets"]) for r in rows),
               "target_with_reference": sum(1 for r in rows for t in r["gold_targets"]
                                            if r["target_votes"].get(t)),
               "pool_files_with_reference_median": statistics.median(
                   [r["pool_files_with_reference"] for r in rows]),
               "bound_votes_median": statistics.median([r["bound_votes_total"] for r in rows]),
               "issue_identifiers_median": statistics.median([r["issue_identifiers"] for r in rows]),
               "arms": {str(k): sum(r["arms"][arm]["hit_at"][str(k)] for r in rows) for k in KS},
               "details": rows}
    ranks = [v for r in rows for v in r["arms"][arm]["gold_ranks"].values() if v]
    summary["arms"]["median_rank"] = statistics.median(ranks) if ranks else None
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()