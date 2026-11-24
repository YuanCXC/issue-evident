"""079 zero-call: does the seed code's call graph actually point at the target file?

078 measured that in 35/42 tasks a seed calls a name that a symbol in the target file
bears. But that test compared LAST SEGMENTS only - a name borne by fifty files passed
it. So 35 is a ceiling on name coincidence, not a set of pointers.

Two resolution arms, because this workspace has two and they do not agree:

  arm P  Repository.resolve - the pristine CuraLoc resolver. It resolves `self.x`,
         `Class.x` and dotted names against the file-local table or the repo-wide
         qualified index, but a bare name (`y()` after `from m import y`) resolves
         ONLY against the same file. Such a call comes back None even though the
         import states exactly where the definition lives. 072 died on this class of
         defect, so both arms are measured rather than assumed.
  arm I  import binding (B1/B2/B3 from 073): the call's root goes through the file's
         own import table to a dotted module, then to the files owning that module.

For each arm:
  T1 per-call binding for seed calls whose last segment the target file bears:
     to-target / to-another-file / not-resolvable.
  T2 the file-level frontier: files the seeds call into that are not seeds. This is
     the candidate set a plan would choose from, and it costs no model call.
  T3 rank that frontier three ways, recall@5:
       sites - edge count;  names - distinct callee names;  spec - specificity weight
       sum over distinct names of 1/(files bearing the name). A name defined in one
       file points at that file; a name defined in fifty points nowhere. It uses only
       the repository's own symbol table, so unlike 074's arm A it transfers.
  T4 background share of the frontier, for lift.

No model calls.
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path
import sqlite3
import statistics
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location("cov079", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)
Repository = coverage.analysis.Repository
memguard = coverage.memguard

spec_b = importlib.util.spec_from_file_location("bind079", ROOT / "scripts/2026-11-20-exact-binding.py")
binding = importlib.util.module_from_spec(spec_b)
spec_b.loader.exec_module(binding)

FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
OUT = ROOT / "runs/s2-recovery/079-call-frontier/20261121-seeds42"
TOPK = 5


def tail(name: str):
    return name.rsplit(".", 1)[-1]


def arm_import(callee, path, table, modules, memo):
    """arm I: bind the call's root through this file's imports, then to owning files.

    `table` is the file's import table, hoisted by the caller: rebuilding it per callee
    re-parses the whole source once per call. `memo` is keyed by (file, callee) because
    two seeds can bind the same local name to different modules.
    """
    key = (path, callee)
    hit = memo.get(key)
    if hit is not None:
        return hit
    parts = callee.split(".")
    root = parts[0]
    if root == "self" or root not in table:
        memo[key] = set()      # self.x binds on this class; arm P covers it
        return memo[key]
    bound = table[root]
    full = ".".join([bound] + parts[1:]) if len(parts) > 1 else bound
    memo[key] = binding.resolve_module(full, modules)
    return memo[key]


def rank_metrics(frontier, sites, names, spec_weight, target_path):
    if not frontier:
        return {"in": False, "sites": None, "names": None, "spec": None,
                "hit_sites": False, "hit_names": False, "hit_spec": False}
    r_sites = [q for q, _ in sites.most_common()]
    r_names = sorted(frontier, key=lambda q: (-len(names[q]), q))
    r_spec = sorted(frontier, key=lambda q: (-spec_weight[q], q))

    def pos(r):
        return r.index(target_path) + 1 if target_path in r else None

    return {"in": target_path in frontier, "sites": pos(r_sites), "names": pos(r_names),
            "spec": pos(r_spec),
            "hit_sites": target_path in r_sites[:TOPK],
            "hit_names": target_path in r_names[:TOPK],
            "hit_spec": target_path in r_spec[:TOPK]}


def rank_variants(frontier, sites, names, spec_weight, target_path, name_owners):
    """Three structural repairs to arm I's frontier, each a defect fix rather than a knob.

    hub_free   drop package `__init__.py` files. A hub re-exports names it does not
               define, so arm I lands on it for any `from pkg import X`, backed or not:
               that is a resolution artefact, not a pointer at behaviour.
    backed     keep only edges whose callee name some symbol actually bears.
    both       the two together.
    """
    hub_free = {q for q in frontier if not q.endswith("/__init__.py")}
    backed = {q: {t for t in names[q] if t in name_owners} for q in frontier}
    backed_only = {q for q in frontier if backed[q]}
    both = {q for q in hub_free if backed.get(q)}
    out = {}
    for label, keep in (("hub_free", hub_free), ("backed", backed_only), ("both", both)):
        sub_sites = Counter({q: sites[q] for q in keep})
        sub_spec = {q: sum(1.0 / len(name_owners[t]) for t in backed[q]) for q in keep}
        out[label] = rank_metrics(keep, sub_sites, {q: backed.get(q, set()) for q in keep},
                                  sub_spec, target_path)
        out[label]["size"] = len(keep)
        out[label]["hub_rank"] = (sorted(keep, key=lambda q: (-sub_spec[q], q)).index(target_path) + 1
                                  if target_path in keep else None)
    return out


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
            target = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set]
            repo = Repository(connection, snapshots[iid], issues[iid]["repo"], issues[iid]["base_commit"])
            try:
                target_path = target[0]
                modules = binding.module_index(repo.source)
                name_owners = defaultdict(set)
                for sym in repo.symbols.values():
                    name_owners[tail(sym.name)].add(sym.path)
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                target_names = {tail(repo.symbols[sid].name) for sid in repo.by_file.get(target_path, [])}

                arms = {}
                for arm in ("P", "I"):
                    pairs = {"to_target": 0, "elsewhere": 0, "unresolved": 0}
                    names_to, names_else = set(), set()
                    sites, names = Counter(), defaultdict(set)
                    tables, memo = {}, {}
                    for p in seeds:
                        source = repo.source.get(p, "")
                        try:
                            tables[p] = binding.bindings(ast.parse(source), p)
                        except SyntaxError:
                            tables[p] = {}
                        for sid in repo.by_file.get(p, []):
                            symbol = repo.symbols[sid]
                            for callee in repo.raw_calls.get(sid, ()):
                                last = tail(callee)
                                if arm == "P":
                                    x = repo.resolve(symbol, callee)
                                    cand = {repo.symbols[x].path} if x is not None else set()
                                else:
                                    cand = arm_import(callee, p, tables[p], modules, memo)
                                if last in target_names:
                                    if not cand:
                                        pairs["unresolved"] += 1
                                    elif target_path in cand:
                                        pairs["to_target"] += 1
                                        names_to.add(last)
                                    else:
                                        pairs["elsewhere"] += 1
                                        names_else.add(last)
                                outside = {q for q in cand if q not in seed_set and q in allowed}
                                for q in outside:
                                    sites[q] += 1
                                    names[q].add(last)
                    frontier = set(sites)
                    # a name the repo's symbol table does not bear carries no specificity:
                    # arm I can land on a module file for `models.CharField` whose tail is
                    # not defined there. Weight it 0 rather than dropping the edge.
                    unbacked = {t for q in frontier for t in names[q] if t not in name_owners}
                    spec_weight = {q: sum(1.0 / len(name_owners[t]) for t in names[q] if t in name_owners)
                                   for q in frontier}
                    arms[arm] = {"pairs": pairs, "names_to": sorted(names_to)[:20],
                                 "names_elsewhere": sorted(names_else)[:20],
                                 "frontier_files": len(frontier),
                                 "unbacked_names": sorted(unbacked)[:20],
                                 "unbacked_edges": sum(1 for q in frontier for t in names[q] if t not in name_owners),
                                 "target_name_owners": {t: len(name_owners[t]) for t in sorted(names_to)[:20]},
                                 "rank": rank_metrics(frontier, sites, names, spec_weight, target_path),
                                 "variants": rank_variants(frontier, sites, names, spec_weight,
                                                           target_path, name_owners)
                                 if arm == "I" else {},
                                 "init_files": sum(1 for q in frontier if q.endswith("/__init__.py")),
                                 "background_share": len(frontier) / max(1, len(allowed - seed_set))}

                rows.append({"iid": iid, "target": target_path,
                             "allowed_files": len(allowed - seed_set), "arms": arms})
                memguard.check(2400, iid)
            finally:
                del repo
                gc.collect()
            if n == 1 or n % 7 == 0 or n == len(missed):
                pr = arms["P"]
                ir = arms["I"]
                print(f"{n}/{len(missed)} {iid} P={pr['pairs']} f={pr['frontier_files']} | "
                      f"I={ir['pairs']} f={ir['frontier_files']} rss={memguard.rss_mb():.0f}MiB",
                      flush=True)

    def med(vals):
        vals = [v for v in vals if v is not None]
        return statistics.median(vals) if vals else None

    summary = {"tasks": len(rows), "arms": {}}
    for arm in ("P", "I"):
        rs = [r["arms"][arm] for r in rows]
        summary["arms"][arm] = {
            "T1_pairs": {k: sum(x["pairs"][k] for x in rs) for k in ("to_target", "elsewhere", "unresolved")},
            "T1_tasks": {k: sum(1 for x in rs if x["pairs"][k] > 0)
                         for k in ("to_target", "elsewhere", "unresolved")},
            "T2_frontier_files_median": med([x["frontier_files"] for x in rs]),
            "T2_frontier_files_max": max(x["frontier_files"] for x in rs),
            "T2_target_in_frontier": sum(1 for x in rs if x["rank"]["in"]),
            "T3_hits": {k: sum(1 for x in rs if x["rank"][k]) for k in ("hit_sites", "hit_names", "hit_spec")},
            "T3_median_rank": {k: med([x["rank"][k] for x in rs])
                               for k in ("sites", "names", "spec")},
            "T4_background_median": med([x["background_share"] for x in rs]),
            "unbacked_edges": sum(x["unbacked_edges"] for x in rs),
            "init_file_share": med([x["init_files"] / max(1, x["frontier_files"]) for x in rs]),
        }
        if arm == "I":
            summary["arms"][arm]["variants"] = {
                k: {"in_frame": sum(1 for x in rs if x["variants"][k]["in"]),
                    "hits_spec": sum(1 for x in rs if x["variants"][k]["hit_spec"]),
                    "median_size": med([x["variants"][k]["size"] for x in rs]),
                    "median_rank_spec": med([x["variants"][k]["hub_rank"] for x in rs])}
                for k in ("hub_free", "backed", "both")}
    summary["details"] = rows
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
