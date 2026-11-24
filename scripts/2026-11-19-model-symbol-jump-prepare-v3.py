"""065 prepare v3: separate the two jobs that v2 wrongly merged.

v2 used S4_calls for both roles and collapsed the callee-binding rate from 3.18% to
0.06%. S4_calls is a token-saving skeleton: its regex keeps only the last dotted
segment (os.path.join -> join), which is fine for bare-name cue matching but destroys
the receiver that symbol resolution needs.

v3 splits them:
  model input   S4_calls skeleton, capped to a bounded number of symbols per file
  resolution    curaloc.call_names, which preserves the full dotted callee name

Both are existing workspace implementations; nothing here re-derives windowing.

Zero model calls. Gold used only for the post-hoc ceiling measurement.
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
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("coverage065v3", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
analysis = coverage.analysis
Repository = analysis.Repository
memguard = coverage.memguard
from curaloc import call_names

skel_spec = importlib.util.spec_from_file_location(
    "m8_skeleton_matrix", ROOT / "scripts/2026-11-11-m8-skeleton-matrix.py")
skeleton = importlib.util.module_from_spec(skel_spec)
skel_spec.loader.exec_module(skeleton)
S4_CALLS = skeleton.s4_calls

import tiktoken
ENCODING = tiktoken.get_encoding("o200k_base")
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
BASE = ROOT / "runs/s2-recovery/065-model-symbol-jump"
SYMBOLS_PER_FILE = 40
PAYLOAD_TARGET = 18000


def module_index(paths):
    """Module name -> files, built with Repository's own module() convention.

    Keys include both the full dotted module and every dotted suffix the importer
    could write, matching how Repository builds its internal index.
    """
    modules = defaultdict(set)
    for path in paths:
        module = Repository.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    return modules


def name_targets(path, source, modules):
    """local name -> unique target path, from this file's own import statements.

    Repository's internal index only registers module paths, so `import_names` yields
    `django.conf.settings` but that key is absent from `modules`; Repository's own file
    graph therefore binds `from django.conf import settings` at the module level only.
    Symbol resolution needs the member binding, so the aliases are read directly here:

      from M import x        -> local x   -> path of M.x if unique, else path of M
      from M import x as y   -> local y   -> same
      import M.x as y        -> local y   -> path of M.x

    Only unambiguous targets are kept; ambiguity is dropped rather than guessed.
    """
    package = Repository.module(path).rsplit(".", 1)[0] if "/" in path else ""
    if path.endswith("/__init__.py"):
        package = Repository.module(path)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    from importlib.util import resolve_name

    def uniq(keys):
        found = set()
        for key in keys:
            found |= (modules.get(key, set()) - {path})
        return next(iter(found)) if len(found) == 1 else None

    bound = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    module = resolve_name("." * node.level + module, package)
                except (ImportError, ValueError):
                    continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                target = uniq([f"{module}.{alias.name}", module]) if module else None
                if target:
                    bound.setdefault(local, set()).add(target)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                target = uniq([alias.name, alias.name.split(".")[0]])
                if target:
                    bound.setdefault(local, set()).add(target)
    return {k: v for k, v in bound.items() if len(v) == 1}


def resolve_callee(repo, name, bound, seed_set):
    """Resolve a dotted callee through the seed file's imports to a definition file."""
    if not name or name.startswith("self."):
        return None
    head, _, rest = name.partition(".")
    targets = bound.get(head)
    if not targets:
        return None
    tp = next(iter(targets))
    if tp in seed_set:
        return None
    if not rest:
        return tp
    if repo.lookup.get((tp, rest), []):
        return tp
    return None


def file_payload(repo, path, limit=SYMBOLS_PER_FILE):
    """S4_calls skeleton per symbol, capped. Ordering: methods/functions before
    classes, then by qualified name, so the cap is deterministic and label-free."""
    lines = repo.source[path].splitlines()
    blocks = []
    for sid in repo.by_file.get(path, []):
        sym = repo.symbols[sid]
        if sym.kind not in ("function", "method"):
            continue
        text = "\n".join(lines[max(0, sym.start - 1):min(len(lines), sym.end)])
        sk = S4_CALLS(text)
        if not sk.strip():
            continue
        blocks.append({"symbol": sym.name, "skeleton": sk})
    blocks.sort(key=lambda b: b["symbol"])
    return blocks[:limit], len(blocks)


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
                # A: model-side payload from capped S4_calls skeletons.
                files_payload, blocks_total = [], 0
                for p in seed_paths:
                    blocks, full = file_payload(repo, p)
                    blocks_total += full
                    files_payload.append({"path": p, "symbols": blocks})
                # B: resolution-side candidates from full dotted callee names.
                bound_by_file = {p: name_targets(p, repo.source[p], modules) for p in seed_paths}
                candidates, by_signal = Counter(), Counter()
                callee_total = resolved_total = 0
                for p in seed_paths:
                    bound = bound_by_file[p]
                    for sid in repo.by_file.get(p, []):
                        node = _node_for(repo, p, sid)
                        if node is None:
                            continue
                        for name in call_names(node):
                            callee_total += 1
                            tp = resolve_callee(repo, name, bound, seed_set)
                            if tp is None:
                                continue
                            resolved_total += 1
                            candidates[tp] += 1
                payload = {"issue": issues[iid]["problem_statement"], "already_read": files_payload}
                estimate = len(ENCODING.encode_ordinary(json.dumps(payload, ensure_ascii=False))) + 128
                row = {"iid": iid, "gold_targets": target, "seed_files": len(seed_paths),
                       "symbols_shown": sum(len(f["symbols"]) for f in files_payload),
                       "symbols_total_in_files": blocks_total,
                       "callee_names": callee_total, "callee_resolved": resolved_total,
                       "callee_binding_rate": round(resolved_total / callee_total, 4) if callee_total else None,
                       "outside_candidate_files": len(candidates),
                       "strict_files": len(candidates),
                       "strict_hit": [t for t in target if t in candidates],
                       "rank_of_target": {t: _rank(candidates, t) for t in target},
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
        "model_side": "S4_calls skeleton, capped per file",
        "resolution_side": "curaloc.call_names (full dotted name) + import binding",
        "symbols_shown": {"median": statistics.median([r["symbols_shown"] for r in rows]),
                          "max": max(r["symbols_shown"] for r in rows)},
        "symbols_total_in_files": {"median": statistics.median([r["symbols_total_in_files"] for r in rows])},
        "callee_binding_rate": {"median": statistics.median(rates) if rates else None,
                                "min": min(rates) if rates else None,
                                "max": max(rates) if rates else None},
        "outside_candidate_files": {"median": statistics.median([r["outside_candidate_files"] for r in rows]),
                                    "max": max(r["outside_candidate_files"] for r in rows)},
        "ceiling_strict": {"targets_hit": sum(len(r["strict_hit"]) for r in rows),
                           "tasks": sum(1 for r in rows if r["strict_hit"])},
        "target_rank": _rank_summary(rows),
        "payload_estimate": {"median": statistics.median(est), "max": max(est),
                             "over_18k": sum(1 for x in est if x > PAYLOAD_TARGET)},
        "elapsed_s": round(time.monotonic() - started, 1),
        "peak_rss_mb": round(peak, 1), "details": rows}
    (out / "preflight-v3.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, ensure_ascii=False, indent=2))


def _node_for(repo, path, sid):
    """Re-parse a function/method body so call_names can walk it.

    Returns None for non-function symbols: variables and classes have no call body
    that call_names could traverse (it expects node.body of a def).
    """
    sym = repo.symbols[sid]
    if sym.kind not in ("function", "method"):
        return None
    lines = repo.source[path].splitlines()
    text = "\n".join(lines[sym.start - 1:sym.end])
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    return None


def _rank(counter, item):
    ordered = sorted(counter, key=lambda p: (-counter[p], p))
    return ordered.index(item) + 1 if item in ordered else None


def _rank_summary(rows):
    ranks = [r["rank_of_target"][t] for r in rows for t in r["gold_targets"]
             if r["rank_of_target"].get(t)]
    if not ranks:
        return {"hits": 0, "median_rank": None, "at5": 0, "at10": 0, "at20": 0}
    return {"hits": len(ranks), "median_rank": statistics.median(ranks),
            "at5": sum(1 for x in ranks if x <= 5), "at10": sum(1 for x in ranks if x <= 10),
            "at20": sum(1 for x in ranks if x <= 20)}


if __name__ == "__main__":
    main()