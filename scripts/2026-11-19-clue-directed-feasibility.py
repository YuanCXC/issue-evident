"""060 zero-call feasibility: can concrete implementation clues reach S1-missed targets?

Two clue-resolution arms on the SAME seeds, issue text and gold untouched:

  local      Repository.resolve only. The stock graph resolves call/base/override
             names inside the defining file, so imported names rarely bind.
  imported   adds import-aware binding: a called or inherited name is resolved
             through the seed file's own import statements to a unique module,
             then to the symbol defined there.

Ordering is mechanical (distinct seed relations, first appearance, path) and uses no
issue text, so this channel is independent of S1's relevance ranking.
Gold is used only for post-hoc scoring. No model calls.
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
spec = importlib.util.spec_from_file_location("coverage060", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard
PRIOR = ROOT / "runs/s2-recovery/054-cross-file-search/20261119-clean-offline299"
ARMS = ("local", "imported")
KS = (5, 10, 20, 50, 64, 100, 200)


def module_index(paths):
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def import_map(path, source, modules):
    """Local name -> unique target path, from this file's own import statements."""
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    bound = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return bound
    for node in ast.walk(tree):
        pairs = []
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    from importlib import import_module  # noqa: F401
                    from importlib.util import resolve_name
                    module = resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                pairs.append((alias.asname or alias.name, f"{module}.{alias.name}" if module else alias.name))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                pairs.append((alias.asname or alias.name.split(".")[0], alias.name))
        else:
            continue
        for local, full in pairs:
            targets = modules.get(full, set()) - {path}
            if len(targets) == 1:
                bound.setdefault(local, set()).add(next(iter(targets)))
    return bound


def resolve_imported(repo, path, name, bound):
    """Bind a called or inherited name through imports, then locate the definition."""
    head, _, rest = name.partition(".")
    targets = bound.get(head)
    if not targets:
        return None
    target = next(iter(targets))
    candidates = [rest] if rest else [head]
    if not rest:
        return None
    for qname in candidates:
        hits = repo.lookup.get((target, qname), [])
        if len(hits) == 1:
            return hits[0]
    # A method call on an imported class: Class.method lives in the same module.
    hits = repo.qualified.get(f"{Repository.module(target)}.{rest}", set())
    return next(iter(hits)) if len(hits) == 1 else None


def clue_edges(repo, seed_paths, bound_by_path, arm):
    seeds = set(seed_paths)
    edges, unresolved = [], Counter()
    for path in sorted(seeds):
        bound = bound_by_path.get(path, {})
        for sid in sorted(repo.by_file.get(path, [])):
            symbol = repo.symbols[sid]
            for kind, names, resolved in (
                    ("call", repo.raw_calls.get(sid, ()), repo.calls[sid]),
                    ("base", repo.raw_bases.get(sid, ()), repo.bases[sid]),
                    ("override", (), repo.overrides[sid])):
                for target in sorted(resolved):
                    other = repo.symbols[target]
                    edges.append({"kind": kind, "from_path": path, "from_symbol": symbol.name,
                                  "target_path": other.path, "target_symbol": other.name,
                                  "resolution": "declared"})
                if arm == "local":
                    continue
                for name in names:
                    if name.startswith("self.") or not name:
                        continue
                    target = resolve_imported(repo, path, name, bound)
                    if target is None:
                        continue
                    if target in resolved:
                        continue
                    other = repo.symbols[target]
                    edges.append({"kind": kind, "from_path": path, "from_symbol": symbol.name,
                                  "target_path": other.path, "target_symbol": other.name,
                                  "resolution": "imported"})
    deduped = {}
    for edge in edges:
        deduped.setdefault((edge["kind"], edge["from_path"], edge["target_symbol"]), edge)
    outside = [e for e in deduped.values() if e["target_path"] not in seeds]
    return list(deduped.values()), outside


def rank_targets(outside):
    weight, first_seen = Counter(), {}
    symbol_weight = defaultdict(int)
    for index, edge in enumerate(outside):
        weight[edge["target_path"]] += 1
        first_seen.setdefault(edge["target_path"], index)
        symbol_weight[(edge["target_path"], edge["target_symbol"])] += 1
    ordered = sorted(weight, key=lambda p: (-weight[p], first_seen[p], p))
    ordered_symbols = sorted(symbol_weight, key=lambda k: (-symbol_weight[k], first_seen.get(k[0], 0), k[0], k[1]))
    return ({p: i + 1 for i, p in enumerate(ordered)}, weight,
            {k: i + 1 for i, k in enumerate(ordered_symbols)}, symbol_weight)


def analyse(repo, original, pool, modules):
    seeds = sorted(set(original["files"][:10]))
    targets = sorted(set(original["gold_files"]) - set(seeds))
    keys = [key for key in original["gold_keys"] if key[0] not in set(seeds)]
    bound_by_path = {p: import_map(p, repo.source[p], modules) for p in seeds}
    pool_set = set(pool)
    # Reference: what a plain one-hop import expansion would already offer.
    one_hop = set().union(*(repo.file_imports[p] for p in seeds)) - set(seeds)
    row = {"iid": original["iid"], "seeds": seeds, "missed_files": len(targets),
           "missed_functions": len(keys), "pool_size": len(pool),
           "one_hop_files": len(one_hop), "arms": {}}
    sample = None
    for arm in ARMS:
        edges, outside = clue_edges(repo, seeds, bound_by_path, arm)
        rank, weight, symbol_rank, symbol_weight = rank_targets(outside)
        clue_files = set(weight)
        target_rows = []
        for path in targets:
            target_rows.append({
                "path": path, "clue_rank": rank.get(path), "clue_weight": weight.get(path, 0),
                "in_pool": path in pool_set, "in_one_hop": path in one_hop,
                "functions": [key for key in keys if key[0] == path],
                "function_ranks": {key[1]: symbol_rank.get((key[0], key[1]))
                                   for key in keys if key[0] == path}})
        outside_pool = [t for t in target_rows if not t["in_pool"]]
        row["arms"][arm] = {
            "clue_edges": len(edges), "clue_edges_outside_seeds": len(outside),
            "resolution": dict(Counter(e["resolution"] for e in outside)),
            "clue_kinds": dict(Counter(e["kind"] for e in outside)),
            "clue_target_files": len(weight), "clue_target_symbols": len(symbol_weight),
            "clue_files_outside_one_hop": len(clue_files - one_hop),
            "clue_files_inside_one_hop": len(clue_files & one_hop),
            "targets": target_rows,
            "targets_reached": sorted(t["path"] for t in target_rows if t["clue_rank"]),
            "targets_reached_outside_one_hop": sorted(t["path"] for t in target_rows
                                                      if t["clue_rank"] and not t["in_one_hop"]),
            "targets_outside_pool": [t["path"] for t in outside_pool],
            "targets_outside_pool_reached": sorted(t["path"] for t in outside_pool if t["clue_rank"]),
            "functions_in_reached_files": sum(len(t["functions"]) for t in target_rows if t["clue_rank"]),
            "functions_exact_reached": [f"{t['path']}::{n}" for t in target_rows
                                        for n, r in t["function_ranks"].items() if r]}
        if arm == "imported":
            sample = sorted(weight, key=lambda p: (rank[p], p))[:200]
    row["ordered_sample_imported"] = sample or []
    row["one_hop_targets"] = sorted(set(targets) & one_hop)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--missed-only", action="store_true",
                        help="restrict to tasks whose S1 top-10 misses a gold file")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    originals = {r["iid"]: r for r in coverage.read_rows(
        ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl")}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    order = [iid for iid in originals if snapshots.get(iid) and iid in issues]
    if args.missed_only:
        order = [iid for iid in order
                 if set(originals[iid]["gold_files"]) - set(originals[iid]["files"][:10])]
    if args.limit:
        order = order[:args.limit]
    out = ROOT / "runs/s2-recovery/060-clue-directed" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    done = {r["iid"]: r for r in coverage.read_rows(target)} if target.exists() else {}
    (out / "manifest.json").write_text(json.dumps({
        "experiment": "060-clue-directed", "mode": "zero-call feasibility",
        "tasks": len(order), "model_calls": 0, "rss_limit_mb": 2400, "arms": list(ARMS),
        "clue": "definition sites of call/base/override targets of symbols defined in the S1 top-10 seeds",
        "excluded": "issue text and gold never enter clue construction or ordering",
        "pool_baseline": str(PRIOR.relative_to(ROOT)).replace("\\", "/") + "/inputs/*.json cards",
        "ordering": "distinct seed relations desc, first appearance, path",
        "gold_use": "offline scoring only"}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    started, peak = time.monotonic(), memguard.rss_mb()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for number, iid in enumerate(order, 1):
            if iid not in done:
                prepared = json.loads((PRIOR / "inputs" / (iid + ".json")).read_text(encoding="utf-8"))
                pool = [c["path"] for c in prepared["cards"]]
                original = originals[iid]
                assert prepared["seeds"] == original["files"][:10]
                repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
                try:
                    modules = module_index(repo.source)
                    row = analyse(repo, original, pool, modules)
                    peak = max(peak, memguard.rss_mb())
                finally:
                    del repo, modules
                    gc.collect()
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                done[iid] = row
                del prepared
            memguard.check(2400, iid)
            if number == 1 or number % 20 == 0 or number == len(order):
                print(f"{number}/{len(order)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(coverage.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    records = [done[iid] for iid in order]
    missed = [r for r in records if r["missed_files"]]
    summary = {"tasks": len(records), "tasks_with_missed_target": len(missed),
               "missed_files": sum(r["missed_files"] for r in records),
               "missed_functions": sum(r["missed_functions"] for r in records),
               "arms": {}, "elapsed_s": round(time.monotonic() - started, 1),
               "peak_rss_mb": round(peak, 1)}
    for arm in ARMS:
        cells = [r["arms"][arm] for r in records]
        entry = {
            "clue_edges_outside_seeds": sum(c["clue_edges_outside_seeds"] for c in cells),
            "resolution": dict(sum((Counter(c["resolution"]) for c in cells), Counter())),
            "clue_kinds": dict(sum((Counter(c["clue_kinds"]) for c in cells), Counter())),
            "clue_target_files_median": statistics.median([c["clue_target_files"] for c in cells]),
            "clue_target_files_mean": round(statistics.mean([c["clue_target_files"] for c in cells]), 1),
            "clue_target_symbols_median": statistics.median([c["clue_target_symbols"] for c in cells]),
            "tasks_with_any_target_reached": sum(bool(c["targets_reached"]) for c in cells),
            "reached_files": sum(len(c["targets_reached"]) for c in cells),
            "reached_files_outside_one_hop": sum(len(c["targets_reached_outside_one_hop"]) for c in cells),
            "clue_files_outside_one_hop": sum(c["clue_files_outside_one_hop"] for c in cells),
            "clue_files_inside_one_hop": sum(c["clue_files_inside_one_hop"] for c in cells),
            "reached_functions_in_reached_files": sum(c["functions_in_reached_files"] for c in cells),
            "exact_function_hits": sum(len(c["functions_exact_reached"]) for c in cells),
            "outside_pool_targets": sum(len(c["targets_outside_pool"]) for c in cells),
            "outside_pool_reached": sum(len(c["targets_outside_pool_reached"]) for c in cells),
            "at_k": {str(k): {"files": sum(1 for c in cells for t in c["targets"]
                                           if t["clue_rank"] and t["clue_rank"] <= k),
                              "functions_in_reached_files": sum(
                                  len(t["functions"]) for c in cells for t in c["targets"]
                                  if t["clue_rank"] and t["clue_rank"] <= k)}
                     for k in KS},
            "outside_pool_at_k": {str(k): sum(
                1 for c in cells for t in c["targets"]
                if not t["in_pool"] and t["clue_rank"] and t["clue_rank"] <= k) for k in KS}}
        summary["arms"][arm] = entry
    summary["per_task_misses"] = [
        {"iid": r["iid"], "missed": r["missed_files"],
         "local": {"reached": len(r["arms"]["local"]["targets_reached"]),
                   "ranks": {t["path"]: t["clue_rank"] for t in r["arms"]["local"]["targets"]}},
         "imported": {"reached": len(r["arms"]["imported"]["targets_reached"]),
                      "outside_pool": len(r["arms"]["imported"]["targets_outside_pool_reached"]),
                      "ranks": {t["path"]: t["clue_rank"] for t in r["arms"]["imported"]["targets"]}}}
        for r in missed]
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_task_misses"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()