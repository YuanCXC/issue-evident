"""065 prepare v2: build skeleton-based seed payloads using the workspace's existing
S4_calls skeleton, then measure the symbol-channel ceiling under that input.

Why v2: v1 used "first 14 lines" of each seed file, which for Python files is almost
entirely import statements - the model could see no function bodies at all. The
workspace already settled this: scripts/2026-11-11-m8-skeleton-matrix.py defines
S4_calls (signature + callees) and the stage-comparison document records it as the
recommended skeleton (usable-cue 4.7% vs 1.5% for control-flow-only, 37.4% token
saving vs full text, paired 9W/8L/97T p=1.0000).

This module imports that S4_calls rather than reimplementing any windowing.

Two things are measured, both zero-call:
  1. prompt shape and cost under S4_calls skeletons, organised per symbol
  2. the symbol-resolution ceiling: for each goal, can a resolver bind a callee that
     the seed code names to a definition OUTSIDE the seeds?

No model calls. Gold is used only for the post-hoc ceiling measurement.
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
import sys
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("coverage065v2", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard

# Reuse the workspace's own skeleton rather than writing a new one.
skel_spec = importlib.util.spec_from_file_location(
    "m8_skeleton_matrix", ROOT / "scripts/2026-11-11-m8-skeleton-matrix.py")
skeleton = importlib.util.module_from_spec(skel_spec)
skel_spec.loader.exec_module(skeleton)
S4_CALLS = skeleton.s4_calls

import tiktoken
ENCODING = tiktoken.get_encoding("o200k_base")
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
BASE = ROOT / "runs/s2-recovery/065-model-symbol-jump"
MAX_SYMBOLS = 8
READ_CAP = 5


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
    """local name -> unique target path, from this file's own import statements."""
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


def symbol_skeletons(repo, path, terms):
    """Per-symbol S4_calls skeleton for one file: the skeleton of each top-level
    function/class body slice, produced by the workspace's own s4_calls."""
    source = repo.source[path]
    lines = source.splitlines()
    blocks = []
    for sid in repo.by_file.get(path, []):
        sym = repo.symbols[sid]
        if sym.kind not in ("function", "method", "class"):
            continue
        start = max(0, sym.start - 1)
        end = min(len(lines), sym.end)
        text = "\n".join(lines[start:end])
        if not text.strip():
            continue
        blocks.append({"symbol": sym.name, "kind": sym.kind,
                       "skeleton": S4_CALLS(text)})
    # Class skeletons swallow their methods; drop class blocks whose content is
    # already represented by their methods so the payload is not double-counted.
    methods = {b["symbol"].split(".")[0] for b in blocks if b["kind"] == "method"}
    blocks = [b for b in blocks if not (b["kind"] == "class" and b["symbol"] in methods)]
    return blocks


def callee_names(blocks):
    """Candidate callee identifiers a model could point at, from the skeletons."""
    names = Counter()
    for b in blocks:
        for line in b["skeleton"].splitlines():
            line = line.strip()
            if not line or line.startswith(("def ", "class ", "async def ")):
                continue
            m = line.split("(")[0].strip()
            if m and m not in ("if", "for", "while", "return", "with", "assert"):
                names[m] += 1
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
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
    (out / "inputs").mkdir(parents=True, exist_ok=True)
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
                files_payload, bind_bound, bind_total = [], 0, 0
                strict_hit, candidates = Counter(), Counter()
                for p in seed_paths:
                    blocks = symbol_skeletons(repo, p, coverage.tokenize_text(issues[iid]["problem_statement"]))
                    files_payload.append({"path": p, "symbols": blocks})
                    bound = bindings(p, repo.source[p], modules)
                    for name in callee_names(blocks):
                        head, _, rest = name.partition(".")
                        bind_total += 1
                        targets = bound.get(head)
                        if not targets:
                            continue
                        bind_bound += 1
                        tp = next(iter(targets))
                        if tp in seed_set:
                            continue
                        candidates[tp] += 1
                        if not rest or len(repo.lookup.get((tp, rest), [])) == 1:
                            strict_hit[tp] += 1
                payload = {"issue": issues[iid]["problem_statement"],
                           "already_read": files_payload}
                estimate = len(ENCODING.encode_ordinary(json.dumps(payload, ensure_ascii=False))) + 128
                row = {"iid": iid, "gold_targets": target,
                       "seed_files": len(seed_paths),
                       "skeleton_blocks": sum(len(f["symbols"]) for f in files_payload),
                       "callee_names": bind_total,
                       "callee_bound": bind_bound,
                       "callee_binding_rate": round(bind_bound / bind_total, 4) if bind_total else None,
                       "outside_candidate_files": len(candidates),
                       "strict_files": len(strict_hit),
                       "strict_hit": [t for t in target if t in strict_hit],
                       "candidate_hit": [t for t in target if t in candidates],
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
    rates = [r["callee_binding_rate"] for r in rows if r["callee_binding_rate"] is not None]
    est = [r["payload_estimate"] for r in rows]
    summary = {
        "tasks": len(rows), "gold_targets": sum(len(r["gold_targets"]) for r in rows),
        "skeleton": "S4_calls from scripts/2026-11-11-m8-skeleton-matrix.py",
        "skeleton_blocks": {"median": statistics.median([r["skeleton_blocks"] for r in rows]),
                            "min": min(r["skeleton_blocks"] for r in rows),
                            "max": max(r["skeleton_blocks"] for r in rows)},
        "callee_binding_rate": {"median": statistics.median(rates) if rates else None,
                                "min": min(rates) if rates else None,
                                "max": max(rates) if rates else None},
        "outside_candidate_files": {"median": statistics.median([r["outside_candidate_files"] for r in rows]),
                                    "max": max(r["outside_candidate_files"] for r in rows)},
        "strict_files_per_task": {"median": statistics.median([r["strict_files"] for r in rows]),
                                  "max": max(r["strict_files"] for r in rows)},
        "ceiling_strict": {"targets_hit": sum(len(r["strict_hit"]) for r in rows),
                           "tasks": sum(1 for r in rows if r["strict_hit"])},
        "ceiling_candidate": {"targets_hit": sum(len(r["candidate_hit"]) for r in rows),
                              "tasks": sum(1 for r in rows if r["candidate_hit"])},
        "payload_estimate": {"median": statistics.median(est), "max": max(est)},
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1), "details": rows}
    (out / "preflight-v2.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()