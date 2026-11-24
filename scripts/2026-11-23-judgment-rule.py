"""110 zero-call: one judgment rule for the补查 stage — does "function-explainable AND seed-adjacent
deserve the slot" beat the mechanical baselines?

The question this round answers, in the user's words:

  一个文件既能从函数实现上解释 issue，又与前 10 个文件有直接关系时，是否值得优先补查？

Design, frozen before the run:

  Candidate set   EVERY file in the pool (frozen S1 ranks 11-300). No candidate is dropped; the
                  rule ranks all of them and takes the top five.
  Features        f_s1     frozen S1 rank, normalised by the pool length: rank 11 -> 1.0,
                           last pool entry -> 0.0
                  f_func   the file's best repository-wide function-BM25 rank, normalised over
                           FUNC_TOP: rank 1 -> 1.0, rank >= FUNC_TOP or no function -> 0.0
                  imp      1 if any of the 10 seeds has a directed forward import to the file
  Score           a * f_s1 + b * f_func + d * (f_func * imp)
                  The interaction is the point: import adjacency earns its extra weight only when
                  the file also has a function that explains the issue. A file with no relevant
                  function keeps imp worth exactly zero, so being merely reachable from the seeds
                  buys nothing. Files outside the import frontier still compete on f_func.
  Control         THE SAME FAMILY WITH d FIXED TO 0. It answers whether any gain comes from the
                  interaction term specifically, rather than from function relevance alone.
  Fitting         Leave-one-repository-out. Each of the 7 repositories present in the 42 is held
                  out in turn; a, b and d are chosen on the other repositories only, then applied
                  unchanged to the held-out tasks. Per-task held-out predictions are aggregated.
  Selection       Grid frozen here: a in {0.5, 1, 2}, b in {0.5, 1, 2}, d in {0, 1, 2, 4, 8}
                  (the control arm searches the same a, b with d forced to 0).
                  Criterion, frozen: maximise training hits@5; tie-break on the summed reciprocal
                  rank of gold; then smaller d, then smaller a, then smaller b.
  No model calls of any kind. Ground truth is the single gold file per task.

The main comparison is `dir_import` = 10/42 from 109. The path arm's 19/42 is a historical model
reading and is quoted for context only, not as a paired baseline.

Memory: one snapshot at a time, closed and collected per task; per-task rows persisted.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard
from curaloc import Repository

spec = importlib.util.spec_from_file_location(
    "cov110", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

OUT = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment"
SINGLES = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/rows.jsonl"
FROZEN = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl"
PRIOR = ROOT / "runs/s2-recovery/109-mechanical-baselines/20261123-base299/rows.jsonl"
STATS = OUT / "stats-cache.sqlite3"

SEEDS = 10
POOL_END = 300
PICKS = 5
FUNC_TOP = 400
GRID_A = (0.5, 1.0, 2.0)
GRID_B = (0.5, 1.0, 2.0)
GRID_D = (0.0, 1.0, 2.0, 4.0, 8.0)


# ---------------------------------------------------------------- feature building

def function_best_ranks(repo, terms):
    """Repository-wide function BM25 over the issue; per file, its best function's 1-based rank.

    Ranks are absolute (they count every ranked function, not only pool functions), because the
    question is where this file's most relevant function sits in the whole repository.
    """
    from coverage004 import BM25, tokenize_text

    keys, counts, lengths = [], [], []
    for sid, sym in repo.symbols.items():
        if sym.kind not in ("function", "method"):
            continue
        text = "\n".join(repo.source[sym.path].splitlines()[sym.start - 1:sym.end])
        toks = tokenize_text(text)
        if not toks:
            continue
        keys.append((sym.path, sym.start, sym.end))
        counts.append(Counter(toks))
        lengths.append(max(1, len(toks)))
    if not keys:
        return {}
    scores = BM25(counts, lengths).score_query(terms)
    order = sorted(range(len(keys)),
                   key=lambda i: (-round(scores[i], 12), keys[i]))
    best = {}
    for position, i in enumerate(order, 1):
        path = keys[i][0]
        if path not in best:
            best[path] = position
    return best


def forward_imports(repo, allowed):
    """Directed seed -> imported file. file_imports is symmetric and cannot be used (095)."""
    modules = defaultdict(set)
    for path in repo.source:
        module = repo.module(path)
        parts = module.split(".")
        for cut in range(len(parts) - 1):
            modules[".".join(parts[cut:])].add(path)
        modules[module].add(path)
    import ast
    adj = defaultdict(set)
    for path, text in repo.source.items():
        if path not in allowed:
            continue
        try:
            tree = ast.parse(text, filename=path)
        except SyntaxError:
            continue
        package = repo.module(path).rsplit(".", 1)[0] if "/" in path else ""
        if path.endswith("/__init__.py"):
            package = repo.module(path)
        for node in ast.walk(tree):
            for name in repo.import_names(node, package):
                targets = modules.get(name, set()) - {path}
                if len(targets) == 1:
                    adj[path].add(next(iter(targets)))
    return adj


def build(a):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(2400)
    OUT.mkdir(parents=True, exist_ok=True)

    frozen = {r["iid"]: r for r in coverage.read_rows(FROZEN)}
    singles = {r["iid"]: r for r in coverage.read_rows(SINGLES) if r.get("status") == "ok"}
    snapshots = {r["iid"]: r["snapshot_id"]
                 for r in coverage.read_rows(coverage.PATHS.derived_snapshot_map)}
    issues = {r["instance_id"]: r for r in coverage.read_rows(coverage.PATHS.issues_jsonl)}
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in open(PRIOR, encoding="utf-8") if l.strip()}

    todo = sorted(prior)
    features_path = OUT / "features.jsonl"
    done = set()
    if features_path.exists():
        done = {json.loads(l)["iid"] for l in open(features_path, encoding="utf-8") if l.strip()}
    todo = [iid for iid in todo if iid not in done]
    if a.limit:
        todo = todo[:a.limit]

    started = time.monotonic()
    with sqlite3.connect(coverage.PATHS.db, uri=True) as connection, \
            sqlite3.connect(STATS) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files "
                      "(version TEXT PRIMARY KEY, statistics TEXT)")
        for n, iid in enumerate(todo, 1):
            seeds = frozen[iid]["files"][:SEEDS]
            seed_set = set(seeds)
            gold = [g for g in dict.fromkeys(frozen[iid]["gold_files"]) if g not in seed_set]
            stats = coverage.file_statistics(connection, cache, snapshots[iid])
            terms = coverage.tokenize_text(issues[iid]["problem_statement"])
            four = coverage.four_routes(*stats, terms)
            ranking = coverage.analysis.rrf(
                four + [coverage.analysis.clean(singles[iid]["files"])])
            pool = ranking[SEEDS:POOL_END]
            pool_set = set(pool)
            span = max(1, len(pool) - 1)

            repo = Repository(connection, snapshots[iid], issues[iid]["repo"],
                              issues[iid]["base_commit"])
            try:
                allowed = {p for p in repo.source if not coverage._is_test_path(p)}
                best = function_best_ranks(repo, terms)
                adj = forward_imports(repo, allowed)
                frontier = set()
                for s in seeds:
                    frontier |= adj.get(s, set())
                frontier -= seed_set
                frontier &= pool_set
            finally:
                del repo
                gc.collect()

            candidates = []
            for offset, path in enumerate(pool):
                rank = offset + SEEDS + 1
                f_s1 = 1.0 - offset / span
                func_rank = best.get(path)
                if func_rank is not None and func_rank <= FUNC_TOP:
                    f_func = 1.0 - (func_rank - 1) / (FUNC_TOP - 1)
                else:
                    f_func = 0.0
                candidates.append({
                    "path": path,
                    "s1_rank": rank,
                    "f_s1": round(f_s1, 6),
                    "func_rank": func_rank,
                    "f_func": round(f_func, 6),
                    "imp": int(path in frontier),
                })

            record = {
                "iid": iid,
                "repo": issues[iid]["repo"].split("/")[-1],
                "gold": gold,
                "pool_size": len(pool),
                "frontier_in_pool": len(frontier),
                "gold_s1_rank": next((i + 1 for i, p in enumerate(ranking) if p in gold), None),
                "candidates": candidates,
            }
            with features_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            del stats, four, ranking, candidates
            gc.collect()
            memguard.check(2400, iid)
            if n == 1 or n % 5 == 0 or n == len(todo):
                el = time.monotonic() - started
                print(f"  {n}/{len(todo)} {iid} pool={len(pool)} frontier={len(frontier)} "
                      f"rss={memguard.rss_mb():.0f}MiB {el:.0f}s", flush=True)

    print(f"features -> {features_path}")


# ---------------------------------------------------------------- fitting and scoring

def rank_candidates(rows, a, b, d, use_interaction):
    """Order one task's candidates by the frozen formula; return paths in order."""
    def score(candidate):
        s = a * candidate["f_s1"] + b * candidate["f_func"]
        if use_interaction:
            s += d * candidate["f_func"] * candidate["imp"]
        return s
    ordered = sorted(rows, key=lambda c: (-round(score(c), 12), c["s1_rank"]))
    return [c["path"] for c in ordered]


def evaluate(tasks, a, b, d, use_interaction):
    """Training criterion: hits@5 then summed reciprocal rank of gold."""
    hits, rr = 0, 0.0
    for task in tasks:
        order = rank_candidates(task["candidates"], a, b, d, use_interaction)
        gold = set(task["gold"])
        if set(order[:PICKS]) & gold:
            hits += 1
        position = next((i + 1 for i, p in enumerate(order) if p in gold), None)
        if position:
            rr += 1.0 / position
    return hits, round(rr, 6)


def fit(tasks, use_interaction):
    """Grid search over the frozen grid; deterministic tie-break."""
    best = None
    for a, b in product(GRID_A, GRID_B):
        for d in ((0.0,) if not use_interaction else GRID_D):
            hits, rr = evaluate(tasks, a, b, d, use_interaction)
            key = (-hits, -rr, d if use_interaction else 0.0, a, b)
            if best is None or key < best[0]:
                best = (key, {"a": a, "b": b, "d": d, "train_hits": hits, "train_rr": rr})
    return best[1]


def mcnemar(only_a, only_b):
    from scipy.stats import binomtest
    n = only_a + only_b
    if n == 0:
        return 1.0
    return float(binomtest(min(only_a, only_b), n, 0.5, alternative="two-sided").pvalue)


def analyse():
    tasks = [json.loads(l) for l in open(OUT / "features.jsonl", encoding="utf-8") if l.strip()]
    tasks.sort(key=lambda t: t["iid"])
    repos = sorted({t["repo"] for t in tasks})

    arms = {"interaction": [], "control": []}
    folds = []
    for repo in repos:
        train = [t for t in tasks if t["repo"] != repo]
        held = [t for t in tasks if t["repo"] == repo]
        for name, use in (("interaction", True), ("control", False)):
            chosen = fit(train, use)
            picks = {}
            for task in held:
                order = rank_candidates(task["candidates"], chosen["a"], chosen["b"],
                                        chosen["d"], use)
                picks[task["iid"]] = order[:PICKS]
            arms[name].append({"held_out": repo, "held_tasks": len(held), "chosen": chosen,
                               "picks": picks})
        folds.append({"held_out": repo, "held_tasks": len(held)})

    # aggregate held-out predictions per task
    final = {}
    for name in arms:
        mapping = {}
        for fold in arms[name]:
            mapping.update(fold["picks"])
        final[name] = mapping

    gold = {t["iid"]: set(t["gold"]) for t in tasks}
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in open(PRIOR, encoding="utf-8") if l.strip()}

    def hits_of(mapping):
        return {iid for iid, picks in mapping.items() if set(picks) & gold[iid]}

    hit_sets = {name: hits_of(mapping) for name, mapping in final.items()}
    base = {
        "sr_next5": {iid for iid, r in prior.items() if r["arms"]["sr_next5"]["hit"]},
        "func_proj": {iid for iid, r in prior.items() if r["arms"]["func_proj"]["hit"]},
        "dir_import": {iid for iid, r in prior.items() if r["arms"]["dir_import"]["hit"]},
    }

    def paired(x, y):
        iids = sorted(gold)
        only_x = sum(1 for i in iids if i in x and i not in y)
        only_y = sum(1 for i in iids if i in y and i not in x)
        both = sum(1 for i in iids if i in x and i in y)
        return {"only_first": only_x, "only_second": only_y, "both": both,
                "neither": len(iids) - only_x - only_y - both,
                "p": mcnemar(only_x, only_y)}

    comparisons = {}
    for name in ("interaction", "control"):
        comparisons[f"{name}_vs_dir_import"] = paired(hit_sets[name], base["dir_import"])
    comparisons["interaction_vs_control"] = paired(hit_sets["interaction"],
                                                   hit_sets["control"])

    # descriptive: how often gold is reachable by each feature at all
    reach = Counter()
    for task in tasks:
        gold_paths = set(task["gold"])
        for candidate in task["candidates"]:
            if candidate["path"] in gold_paths:
                reach["tasks"] += 1
                reach["gold_imp"] += candidate["imp"]
                reach["gold_f_func_positive"] += int(candidate["f_func"] > 0)
                reach["gold_in_func_top400"] += int(
                    candidate["func_rank"] is not None and candidate["func_rank"] <= FUNC_TOP)
                reach["gold_both"] += int(candidate["imp"] and candidate["f_func"] > 0)

    summary = {
        "tasks": len(tasks),
        "repos": {repo: sum(1 for t in tasks if t["repo"] == repo) for repo in repos},
        "folds": folds,
        "hits": {**{k: len(v) for k, v in base.items()},
                 **{k: len(v) for k, v in hit_sets.items()}},
        "comparisons": comparisons,
        "fold_choices": {name: [{"held_out": f["held_out"], "chosen": f["chosen"]}
                                for f in arms[name]] for name in arms},
        "gold_feature_reach": dict(reach),
        "path_arm_reference": 19,
        "frozen": {"seeds": SEEDS, "pool_end": POOL_END, "picks": PICKS,
                   "func_top": FUNC_TOP,
                   "grid_a": list(GRID_A), "grid_b": list(GRID_B), "grid_d": list(GRID_D)},
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    with (OUT / "picks.jsonl").open("w", encoding="utf-8") as stream:
        for iid in sorted(gold):
            stream.write(json.dumps({
                "iid": iid,
                "gold": sorted(gold[iid]),
                "interaction": final["interaction"][iid],
                "control": final["control"][iid],
                "hits": {k: iid in v for k, v in {**base, **hit_sets}.items()},
            }, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--analyse-only", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if not a.analyse_only:
        build(a)
    analyse()


if __name__ == "__main__":
    main()
