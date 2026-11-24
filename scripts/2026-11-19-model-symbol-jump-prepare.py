"""065 prepare: zero-call check of the symbol-resolution channel before any model call.

Builds the exact prompt payload for the 42 S1-miss tasks and measures:
  - how well seed files' imports bind to unique modules (the resolver's ceiling)
  - how many resolvable "called but not defined here" symbols exist per task
  - whether the gold target is among those resolvable definitions at all
  - prompt token estimates under the existing budget

No model calls. Gold used only for the post-hoc reachability check.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import statistics
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("coverage065", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
PRIOR = ROOT / "runs/s2-recovery/054-cross-file-search/20261119-clean-offline299"
BASE = ROOT / "runs/s2-recovery/065-model-symbol-jump"
SEED_LINES = 14
MAX_SYMBOLS = 8
READ_CAP = 5
import tiktoken
ENCODING = tiktoken.get_encoding("o200k_base")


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
    """local name -> unique target path, from this file's own imports."""
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    bound, total, unique = {}, 0, 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return bound, 0, 0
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
            total += 1
            targets = modules.get(full, set()) - {path}
            if len(targets) == 1:
                unique += 1
                bound.setdefault(local, set()).add(next(iter(targets)))
    return bound, total, unique


def seed_window(source, lines=SEED_LINES):
    """Same coarse extraction style as prior experiments: numbered leading lines."""
    body = source.splitlines()
    return "\n".join(f"{i+1}: {body[i][:160]}" for i in range(min(lines, len(body))))


def prepare(out, limit=None):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = [iid for iid, r in frozen.items()
              if set(r["gold_files"]) - set(r["files"][:10])]
    missed = [iid for iid in missed if iid in snapshots and iid in issues]
    missed.sort()
    if limit:
        missed = missed[:limit]
    out.mkdir(parents=True, exist_ok=True)
    (out / "inputs").mkdir(exist_ok=True)
    manifest = {"experiment": "065-model-symbol-jump", "mode": "prepare",
                "tasks": len(missed), "model_calls": 0, "rss_limit_mb": 2400,
                "seed_lines": SEED_LINES, "max_symbols": MAX_SYMBOLS, "read_cap": READ_CAP,
                "frozen_reference": str(FROZEN.relative_to(ROOT)).replace("\\", "/"),
                "gold_use": "post-hoc reachability check only"}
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
                windows, bind_total, bind_unique = [], 0, 0
                resolvable = Counter()
                for p in seed_paths:
                    windows.append({"path": p, "source": seed_window(repo.source[p])})
                    bound, total, unique = bindings(p, repo.source[p], modules)
                    bind_total += total
                    bind_unique += unique
                    for sid in repo.by_file.get(p, []):
                        names = list(repo.raw_calls.get(sid, ())) + list(repo.raw_bases.get(sid, ()))
                        for name in names:
                            if not name or name.startswith("self."):
                                continue
                            head, _, rest = name.partition(".")
                            targets = bound.get(head)
                            if not targets:
                                continue
                            tp = next(iter(targets))
                            if tp in set(seed_paths):
                                continue
                            if rest:
                                hit = repo.lookup.get((tp, rest), [])
                                if len(hit) == 1:
                                    resolvable[tp] += 1
                            else:
                                resolvable[tp] += 1
                payload = {"issue": issues[iid]["problem_statement"],
                           "already_read": windows}
                estimate = len(ENCODING.encode_ordinary(json.dumps(payload, ensure_ascii=False))) + 128
                row = {"iid": iid, "seeds": seeds, "seed_paths_available": len(seed_paths),
                       "gold_targets": target,
                       "import_bindings_total": bind_total,
                       "import_bindings_unique": bind_unique,
                       "binding_rate": round(bind_unique / bind_total, 4) if bind_total else None,
                       "resolvable_files": len(resolvable),
                       "resolvable_top": [{"path": p, "count": c} for p, c in resolvable.most_common(20)],
                       "gold_resolvable": [t for t in target if t in resolvable],
                       "payload_estimate": estimate}
                rows.append(row)
                with (out / "inputs" / (iid + ".json")).open("w", encoding="utf-8") as stream:
                    json.dump({"payload": payload, "row": row}, stream, ensure_ascii=False)
                peak = max(peak, memguard.rss_mb())
            finally:
                del repo
                gc.collect()
            memguard.check(2400, iid)
            if number == 1 or number % 7 == 0 or number == len(missed):
                print(f"{number}/{len(missed)} {iid} rss={memguard.rss_mb():.0f}MiB "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    rates = [r["binding_rate"] for r in rows if r["binding_rate"] is not None]
    resolvables = [r["resolvable_files"] for r in rows]
    estimates = [r["payload_estimate"] for r in rows if r["payload_estimate"]]
    summary = {
        "tasks": len(rows),
        "gold_targets_total": sum(len(r["gold_targets"]) for r in rows),
        "gold_resolvable_total": sum(len(r["gold_resolvable"]) for r in rows),
        "tasks_with_gold_resolvable": sum(1 for r in rows if r["gold_resolvable"]),
        "binding_rate": {"median": statistics.median(rates) if rates else None,
                         "min": min(rates) if rates else None,
                         "max": max(rates) if rates else None},
        "resolvable_files_per_task": {"median": statistics.median(resolvables) if resolvables else None,
                                      "min": min(resolvables) if resolvables else None,
                                      "max": max(resolvables) if resolvables else None},
        "payload_estimate": {"median": statistics.median(estimates) if estimates else None,
                             "max": max(estimates) if estimates else None},
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1),
        "details": rows}
    (out / "preflight.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    prepare(BASE / args.run_id, args.limit)


if __name__ == "__main__":
    main()