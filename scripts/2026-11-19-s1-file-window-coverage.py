"""Measure 045 fused S1 file windows, before S2 admission, without model calls."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import gc
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]
import memguard
from coverage004 import BM25
from pool import Pool, _is_test_path, tokenize_text
from src.config.paths import PATHS

spec = importlib.util.spec_from_file_location(
    "singlelist_analysis", ROOT / "experiments/045-curaloc-model-prompt/analyse.py")
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)

SOURCE = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300"
REFERENCE = ROOT / "runs/s1-file-selection/043-curaloc-multi-route/20261118-multiroute300/rows.jsonl"
KS = (1, 3, 5, 10, 15, 20, 50)
LIMIT_MB = 2400


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def symbol_names(source):
    """Mirror Repository.add_symbols names, omitting graph/signature construction."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    result = []
    seen = set()

    def visit(body, parent=None):
        for node in body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = node.name if parent is None else f"{parent}.{node.name}"
                result.append(name)
                seen.add(name)
                visit(node.body, name)
            elif parent is None and isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in seen:
                        result.append(target.id)
                        seen.add(target.id)

    visit(tree.body)
    return result


def file_statistics(connection, cache, snapshot):
    paths, counters, lengths, names = [], [], [], []
    query = (
        "SELECT m.path, f.file_version_id, f.payload_json "
        "FROM snapshot_file_memberships m JOIN file_versions f USING(file_version_id) "
        "WHERE m.snapshot_id=? AND f.status='materialized_searchable' ORDER BY m.path")
    for path, version, payload in connection.execute(query, (snapshot,)):
        if not path.endswith(".py"):
            continue
        saved = cache.execute("SELECT statistics FROM files WHERE version=?", (version,)).fetchone()
        if saved:
            stats = json.loads(saved[0])
        else:
            content = json.loads(payload).get("content")
            if not isinstance(content, str):
                continue
            terms = tokenize_text(content)
            stats = [dict(Counter(terms)), len(terms), symbol_names(content)]
            cache.execute("INSERT INTO files VALUES (?,?)", (version, json.dumps(stats)))
        paths.append(path)
        counters.append(Counter(stats[0]))
        lengths.append(max(1, stats[1]))
        names.append(stats[2])
    cache.commit()
    return paths, counters, lengths, names


def four_routes(paths, counters, lengths, names, terms):
    """Same ranking, PRF and tie order as 045.analyse.four_routes."""
    content = BM25(counters, lengths)
    scores1 = content.score_query(terms)
    r1 = sorted(range(len(paths)), key=lambda i: (-scores1[i], i))
    path_counters = [Counter({t: analysis.PATH_REPEAT for t in tokenize_text(p)}) for p in paths]
    path_bm25 = BM25(path_counters, [max(1, analysis.PATH_REPEAT * sum(c.values()))
                                  for c in path_counters])
    scores2 = path_bm25.score_query(terms)
    r2 = sorted(range(len(paths)), key=lambda i: (-scores2[i], i))
    query = set(terms)
    scores3 = [sum(len(set(tokenize_text(name)) & query) for name in group) for group in names]
    r3 = sorted(range(len(paths)), key=lambda i: (-scores3[i], i))
    extra = Counter()
    for i in r1[:analysis.PRF_FILES]:
        for term, count in counters[i].items():
            if term not in query and term in content.idf:
                extra[term] += content.idf[term] * count
    expanded = list(terms) + [term for term, _ in extra.most_common(analysis.PRF_TERMS)]
    scores4 = content.score_query(expanded)
    r4 = sorted(range(len(paths)), key=lambda i: (-scores4[i], i))
    return [[paths[i] for i in route if not _is_test_path(paths[i])]
            for route in (r1, r2, r3, r4)]


def measure(ranking, gold_keys, gold_file_paths):
    gold_files = set(gold_file_paths)
    result = {}
    for k in KS:
        selected = set(ranking[:k])
        result[str(k)] = {
            "selected_files": len(selected),
            "gold_files": len(gold_files & selected),
            "gold_functions": sum(path in selected for path, _ in gold_keys),
            "any_hit": bool(gold_files & selected),
            "complete": bool(gold_files) and gold_files <= selected,
            "function_complete": bool(gold_keys) and all(path in selected for path, _ in gold_keys),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    memguard.watch(LIMIT_MB)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    out = ROOT / "runs/s1-file-selection/045-curaloc-model-prompt" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    target = out / "rows.jsonl"
    existing = {r["iid"]: r for r in read_rows(target)} if target.exists() else {}
    previous_path = out / "summary.json"
    previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.exists() else {}
    singles = {r["iid"]: r for r in read_rows(SOURCE / "rows.jsonl")
               if r.get("status") == "ok" and r.get("files")}
    references = {r["iid"]: r for r in read_rows(REFERENCE)}
    iids = sorted(singles.keys() & references.keys())
    if args.limit:
        iids = iids[:args.limit]
    snapshots = {r["iid"]: r["snapshot_id"] for r in read_rows(PATHS.derived_snapshot_map)
                 if r["iid"] in singles}
    issues = {r["instance_id"]: r for r in read_rows(PATHS.issues_jsonl)
              if r["instance_id"] in singles}
    replies = {r["iid"]: r["text"] for r in read_rows(
        ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300/requests.jsonl")
        if r.get("stage") == "files" and r.get("status") == "ok"}
    manifest = {"source": str(SOURCE.relative_to(ROOT)), "tasks": len(iids),
                "scope": "S1 fused file windows before S2, gold-file labels from 043",
                "model_calls": 0, "ks": KS, "rss_limit_mb": LIMIT_MB,
                "function_projection": "gold function covered iff its file is selected"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    started = time.monotonic()
    peak = memguard.rss_mb()
    with sqlite3.connect(PATHS.db, uri=True) as connection, \
            sqlite3.connect(out / "file-statistics.sqlite3") as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS files (version TEXT PRIMARY KEY, statistics TEXT)")
        for number, iid in enumerate(iids, 1):
            if iid not in existing:
                stats = file_statistics(connection, cache, snapshots[iid])
                four = four_routes(*stats, tokenize_text(issues[iid]["problem_statement"]))
                pure = analysis.rrf(four)
                historical = analysis.rrf(four + [analysis.clean(analysis.three_perspective_union(replies[iid]))])
                reference = references[iid]
                assert pure[:10] == reference["arms"]["M0_four"]["files"], (iid, "pure-four mismatch")
                assert historical[:10] == reference["arms"]["M1_nom_union"]["files"], (iid, "historical fifth-route mismatch")
                ranking = analysis.rrf(four + [analysis.clean(singles[iid]["files"])])
                row = {"iid": iid, "gold_keys": reference["gold_keys"],
                       "gold_files": reference["gold_files"], "files": ranking[:max(KS)],
                       "metrics": measure(ranking, reference["gold_keys"], reference["gold_files"]),
                       "reproduced_pure_four_top10": True, "reproduced_historical_fifth_top10": True}
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                existing[iid] = row
                peak = max(peak, memguard.rss_mb())
                del stats, four, pure, historical, ranking
                gc.collect()
            memguard.check(LIMIT_MB, iid)
            if number % 10 == 0 or number == len(iids) or number == 1:
                print(f"{number}/{len(iids)} rss={memguard.rss_mb():.0f}MiB "
                      f"Pool._cache={len(Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    records = [existing[iid] for iid in iids]
    for row in records:
        row["metrics"] = measure(row["files"], row["gold_keys"], row["gold_files"])
    temporary = target.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    temporary.replace(target)
    summary = {"tasks": len(records), "nonempty_tasks": sum(bool(r["gold_keys"]) for r in records),
               "file_nonempty_tasks": sum(bool(r["gold_files"]) for r in records),
               "gold_functions": sum(len(r["gold_keys"]) for r in records),
               "gold_files": sum(len(r["gold_files"]) for r in records),
               "ks": {}, "peak_rss_mb": round(max(peak, previous.get("peak_rss_mb", 0)), 1),
               "elapsed_s": round(time.monotonic()-started + previous.get("elapsed_s", 0), 1),
               "reproduction_checks": len(records)}
    for k in KS:
        values = [r["metrics"][str(k)] for r in records]
        sums = {key: sum(v[key] for v in values) for key in values[0]}
        sums["file_micro_recall"] = sums["gold_files"] / summary["gold_files"]
        sums["function_micro_coverage"] = sums["gold_functions"] / summary["gold_functions"]
        sums["complete_rate"] = sums["complete"] / summary["file_nonempty_tasks"]
        sums["hit_rate"] = sums["any_hit"] / summary["file_nonempty_tasks"]
        sums["function_complete_rate"] = sums["function_complete"] / summary["nonempty_tasks"]
        summary["ks"][str(k)] = sums
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
