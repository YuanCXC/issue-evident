"""095 zero-call: redo the import channel with DIRECTED imports.

093 and 094 both read `Repository.file_imports`, which curaloc.py builds as an UNDIRECTED
adjacency: it writes `file_imports[path].add(target)` and `file_imports[target].add(path)`
symmetrically (curaloc.py:113-114). So what 093 called "the seeds' import neighbourhood"
also contains every file that imports a seed - the reverse dependency direction.

That is a real defect in both rounds, not a choice: a file that imports a seed has not been
pointed at by the code we read. It is downstream of us, and no chain of reasoning from the
issue through the seeds' behaviour reaches it.

Measured here, all directed (seed -> imported file only):

  forward      files the seeds import
  forward_b    above, minus package __init__.py (re-export hubs, as 079 did for calls)
  reverse      files that import a seed - what the undirected build silently added
  call         the import-binding call frontier, for the strict-subset check

Also reports pool sizes, because the earlier rounds' 111.5 median was inflated by the
reverse direction and every ordering result was computed on the inflated pool.

No model calls.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
from collections import defaultdict
import sqlite3
import statistics
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov095", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind095", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/095-directed-imports/20261122-directed42"


def tail(name):
    return name.rsplit(".", 1)[-1]


def directed_imports(repo, allowed):
    """seed -> imported file, built from the import statements themselves.

    `file_imports` cannot be used because curaloc.py makes it symmetric. This walks each
    file's own import nodes and resolves them the same way the repository does, keeping
    direction.
    """
    modules = binding.module_index(repo.source)
    forward = defaultdict(set)
    for path in repo.source:
        if path not in allowed or path.endswith("/__init__.py"):
            continue
        try:
            table = binding.bindings(coverage.ast.parse(repo.source.get(path, "")), path)
        except SyntaxError:
            continue
        for local, dotted in table.items():
            for q in binding.resolve_module(dotted, modules):
                if q != path and q in allowed:
                    forward[path].add(q)
    return forward


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    snapshots = {r["iid"]: r["snapshot_id"] for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    missed = sorted(iid for iid, r in frozen.items()
                    if set(r["gold_files"]) - set(r["files"][:10]) and iid in snapshots and iid in issues)
    if a.limit:
        missed = missed[:a.limit]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection:
        for n, iid in enumerate(missed, 1):
            seeds = frozen[iid]["files"][:10]
            seed_set = set(seeds)
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set][0]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                modules = binding.module_index(repo.source)
                forward = directed_imports(repo, allowed)

                fwd = set()
                for p in seeds:
                    fwd |= forward.get(p, set())
                fwd -= seed_set
                fwd_nohub = {q for q in fwd if not q.endswith("/__init__.py")}

                # reverse direction: who imports a seed
                rev = {p for p, outs in forward.items() if outs & seed_set}
                rev -= seed_set
                rev_nohub = {q for q in rev if not q.endswith("/__init__.py")}

                # the undirected build, for comparison against 093/094
                und = set()
                for p in seeds:
                    und |= repo.file_imports.get(p, set())
                und -= seed_set
                und_nohub = {q for q in und if not q.endswith("/__init__.py")}

                # call frontier as 079 defined it
                calls = set()
                for p in seeds:
                    try:
                        table = binding.bindings(coverage.ast.parse(repo.source.get(p, "")), p)
                    except SyntaxError:
                        continue
                    for sid in repo.by_file.get(p, []):
                        for callee in repo.raw_calls.get(sid, ()):
                            root = callee.split(".")[0]
                            if root == "self" or root not in table:
                                continue
                            bound = table[root]
                            full = ".".join([bound] + callee.split(".")[1:]) if "." in callee else bound
                            for q in binding.resolve_module(full, modules):
                                if q != p and q not in seed_set and q in allowed \
                                        and not q.endswith("/__init__.py"):
                                    calls.add(q)

                rows.append({
                    "iid": iid, "target": target,
                    "fwd": len(fwd), "fwd_nohub": len(fwd_nohub),
                    "rev": len(rev), "rev_nohub": len(rev_nohub),
                    "und_nohub": len(und_nohub), "call": len(calls),
                    "target_in_fwd": target in fwd,
                    "target_in_fwd_nohub": target in fwd_nohub,
                    "target_in_rev_nohub": target in rev_nohub,
                    "target_in_und_nohub": target in und_nohub,
                    "target_in_call": target in calls,
                    "call_only": target in calls and target not in fwd_nohub,
                })
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                r = rows[-1]
                print(f"{n}/{len(missed)} {iid} fwd={r['fwd']} fwd_nohub={r['fwd_nohub']} "
                      f"rev={r['rev']} call={r['call']} "
                      f"in_fwd={r['target_in_fwd_nohub']} in_rev={r['target_in_rev_nohub']} "
                      f"rss={memguard.rss_mb():.0f}MiB", flush=True)

    def med(xs):
        return statistics.median(xs) if xs else None

    summary = {
        "tasks": len(rows),
        "coverage": {
            "forward_nohub": sum(1 for r in rows if r["target_in_fwd_nohub"]),
            "reverse_nohub": sum(1 for r in rows if r["target_in_rev_nohub"]),
            "undirected_nohub": sum(1 for r in rows if r["target_in_und_nohub"]),
            "call": sum(1 for r in rows if r["target_in_call"]),
        },
        "pool_sizes": {
            "forward_median": med([r["fwd"] for r in rows]),
            "forward_nohub_median": med([r["fwd_nohub"] for r in rows]),
            "forward_nohub_max": max(r["fwd_nohub"] for r in rows),
            "reverse_nohub_median": med([r["rev_nohub"] for r in rows]),
            "undirected_nohub_median": med([r["und_nohub"] for r in rows]),
            "call_median": med([r["call"] for r in rows]),
        },
        "call_only": sum(1 for r in rows if r["call_only"]),
        "details": rows,
    }
    fwd_only = [r["iid"] for r in rows
                if r["target_in_fwd_nohub"] and not r["target_in_call"]]
    rev_only = [r["iid"] for r in rows
                if r["target_in_rev_nohub"] and not r["target_in_fwd_nohub"]]
    summary["forward_only_iids"] = fwd_only
    summary["reverse_only_iids"] = rev_only
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
