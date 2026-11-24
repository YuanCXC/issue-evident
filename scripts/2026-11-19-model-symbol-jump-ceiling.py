"""065 diagnostic: what is the reachable ceiling of the symbol channel, under three
resolver strengths? Decides whether the model step can possibly beat the 7/42 baseline.

Ceilings measured per gold target file:
  strict    seed calls/bases whose head binds through imports to a unique module and
            whose tail resolves to a unique definition there  (the shipped resolver)
  name_only any definition in the repo whose qualified or bare name equals a name
            called/inherited in the seed files, ignoring import binding entirely
  substring the target file defines a symbol whose name appears in the seed source

Also reports the call-level import-binding rate (the earlier prepare reported the
import-statement-level rate, which is a different and less relevant quantity).

No model calls. Gold used only for ceiling measurement.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage065d", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
BASE = ROOT / "runs/s2-recovery/065-model-symbol-jump"


def module_index(paths):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def bindings(path, source, modules):
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    bound = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return bound
    from importlib.util import resolve_name
    for node in ast.walk(tree):
        pairs = []
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    continue
            pairs += [(a.asname or a.name, f"{module}.{a.name}" if module else a.name)
                      for a in node.names if a.name != "*"]
        elif isinstance(node, ast.Import):
            pairs += [(a.asname or a.name.split(".")[0], a.name) for a in node.names]
        else:
            continue
        for local, full in pairs:
            targets = modules.get(full, set()) - {path}
            if len(targets) == 1:
                bound.setdefault(local, set()).add(next(iter(targets)))
    return bound


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10])
                    and iid in snapshots and iid in issues)
    out = BASE / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    started, peak = time.monotonic(), memguard.rss_mb()
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for number, iid in enumerate(missed, 1):
            original = frozen[iid]
            seeds = list(original["files"][:10])
            gold = list(dict.fromkeys(original["gold_files"]))
            target = [g for g in gold if g not in set(seeds)]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                modules = module_index(repo.source)
                seed_paths = [p for p in seeds if p in allowed]
                seed_set = set(seed_paths)
                strict, name_only = Counter(), Counter()
                call_total = call_bound = 0
                seed_text_token = set()
                for p in seed_paths:
                    bound = bindings(p, repo.source[p], modules)
                    seed_text_token |= set(coverage.tokenize_text(repo.source[p]))
                    for sid in repo.by_file.get(p, []):
                        names = list(repo.raw_calls.get(sid, ())) + list(repo.raw_bases.get(sid, ()))
                        for name in names:
                            if not name or name.startswith("self."):
                                continue
                            call_total += 1
                            head, _, rest = name.partition(".")
                            targets = bound.get(head)
                            if targets:
                                call_bound += 1
                                tp = next(iter(targets))
                                if tp not in seed_set:
                                    if not rest or len(repo.lookup.get((tp, rest), [])) == 1:
                                        strict[tp] += 1
                            # name-only: ignore binding, look up the tail name anywhere
                            tail = rest or head
                            if len(tail) > 3:
                                for q in repo.qualified.get(tail, set()):
                                    qp = repo.symbols[q].path
                                    if qp not in seed_set:
                                        name_only[qp] += 1
                # substring ceiling: does the target define a symbol whose name tokens
                # all appear somewhere in the seed source?
                sub_hit = []
                for t in target:
                    names_here = [repo.symbols[s].name for s in repo.by_file.get(t, [])]
                    if any(set(coverage.tokenize_text(n)) <= seed_text_token and set(coverage.tokenize_text(n))
                           for n in names_here):
                        sub_hit.append(t)
                rows.append({"iid": iid, "gold_targets": target,
                             "call_names": call_total, "call_names_bound": call_bound,
                             "call_binding_rate": round(call_bound / call_total, 4) if call_total else None,
                             "strict_files": len(strict), "name_only_files": len(name_only),
                             "strict_hit": [t for t in target if t in strict],
                             "name_only_hit": [t for t in target if t in name_only],
                             "substring_hit": sub_hit})
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 7 == 0 or number == len(missed):
                print(f"{number}/{len(missed)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    rates = [r["call_binding_rate"] for r in rows if r["call_binding_rate"] is not None]
    summary = {
        "tasks": len(rows), "gold_targets": sum(len(r["gold_targets"]) for r in rows),
        "call_binding_rate": {"median": statistics.median(rates) if rates else None,
                              "min": min(rates) if rates else None,
                              "max": max(rates) if rates else None},
        "ceiling_strict": {"targets_hit": sum(len(r["strict_hit"]) for r in rows),
                           "tasks": sum(1 for r in rows if r["strict_hit"])},
        "ceiling_name_only": {"targets_hit": sum(len(r["name_only_hit"]) for r in rows),
                              "tasks": sum(1 for r in rows if r["name_only_hit"])},
        "ceiling_substring": {"targets_hit": sum(len(r["substring_hit"]) for r in rows),
                              "tasks": sum(1 for r in rows if r["substring_hit"])},
        "candidate_files_per_task": {
            "strict_median": statistics.median([r["strict_files"] for r in rows]),
            "name_only_median": statistics.median([r["name_only_files"] for r in rows]),
            "name_only_max": max(r["name_only_files"] for r in rows)},
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1), "details": rows}
    (out / "ceiling.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()