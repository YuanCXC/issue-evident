"""Recount reachability for the 188 targets outside the original candidate table."""

from __future__ import annotations

import ast
import gc
import importlib.util
import json
import sqlite3
import time
import warnings
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "multi_graph_routing", Path(__file__).with_name("2026-12-05-s3-multi-graph-routing.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
G, X, T = M.G, M.X, M.T
OUT = M.RUN.with_name("20261205-reachability-audit")
CALLS = T.RUNS / "187-s3-cross-window-chains/20261205-cross-window/s0-sensitivity"


class Reachability(G.WindowGraphs):
    def __init__(self, *args):
        super().__init__(*args)
        self.sites = []

    def dependency_candidates(self, key, stmt):
        self.sites.append((key, stmt))
        yield from super().dependency_candidates(key, stmt)

    def dependency_closure(self):
        pending = deque(self.sites)
        visited = set(self.sites)
        reached = {key for key, _ in self.sites}
        expanded_callees = set()
        while pending:
            key, stmt = pending.popleft()
            flow = self.flow(key)
            upstream = [(key, guard) for guard in flow.controls[stmt]]
            for name in flow.readers[stmt]:
                earlier = [w for w in flow.writers[name] if w.lineno < stmt.lineno]
                upstream.extend((key, writer) for writer in earlier[-2:])
            fn = self.functions[key]
            owner = self.owner.get((key[0], fn))
            local, arguments = self.local_bindings(key)
            for node in flow.expressions[stmt]:
                if isinstance(node, ast.Call):
                    entity, _ = self.calls.target(key[0], fn, owner[1] if owner else None,
                                                  set(local) | arguments, node)
                    target = self.index.names.get(entity)
                    if target in self.functions:
                        reached.add(target)
                    if target in self.functions and target not in expanded_callees:
                        expanded_callees.add(target)
                        upstream.extend((target, endpoint) for endpoint, _ in self.flow(target).statements
                                        if isinstance(endpoint, G.ENDPOINTS))
            for point in upstream:
                if point not in visited:
                    visited.add(point)
                    pending.append(point)
        return reached

    def override_closure(self):
        edges = self.class_edges()
        reached = set()
        for key, fn in self.functions.items():
            owner = self.owner.get((key[0], fn))
            if owner is None or fn.name not in self.named:
                continue
            if not (key[1] in self.mentions or owner[1].name in self.issue_names
                    or len(self.qualified[fn.name]) == 1):
                continue
            pending, visited, family = [owner], {owner}, set()
            while pending:
                cls = pending.pop()
                family.update(self.class_members[cls].get(fn.name, []))
                new = edges[cls] - visited
                pending.extend(new)
                visited.update(new)
            if len(family) > 1:
                reached.update(family)
        return reached


def inspect(db, raw, original):
    files = raw["files"]
    sources = {p: t for p, t in M.S163.sources_for(db, raw["snapshot_id"], files).items()
               if t is not None and p.endswith(".py")}
    units = {p: [] for p in files}
    spans = defaultdict(set)
    for member in raw["members"].values():
        path, name = key = tuple(member["key"])
        start, end = member["span"]
        spans[key].add((start, end))
        units[path].append({"qualified_name": name, "start_line": start, "end_line": end})
    unique = {key: next(iter(spans[key])) for key in spans if len(spans[key]) == 1}
    unique.update({X.key_of(c): (c["start"], c["end"]) for c in original})
    with closing(X.S174.SourceIndex(sources, units)) as index:
        graph = Reachability(index, files, unique, original, raw["issue"], X)
        uncapped = {family: {key for _, _, refs in generate() for key, _ in refs}
                    for family, generate in (("R", graph.read_write), ("D", graph.dependencies),
                                             ("H", graph.overrides))}
        closure = {"R": uncapped["R"], "D": graph.dependency_closure(), "H": graph.override_closure()}
        assert all(uncapped[g] <= closure[g] for g in uncapped)
        return uncapped, closure, set(graph.functions)


def targets_of(row):
    return set(map(tuple, row["gold_in_window"])) - set(map(tuple, row["legacy_cards"]))


def main():
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    M.memguard.watch(M.RSS_LIMIT)
    source = M.RUN / "score/rows.jsonl"
    assert M.S153.text_hash(source) == M.S162.jload(source.with_name("summary.json"))["rows_sha256"]
    prior = T.rows(source)
    call_path = CALLS / "rows.jsonl"
    assert M.S153.text_hash(call_path) == M.S162.jload(CALLS / "summary.json")["rows_sha256"]
    calls = T.indexed(call_path)
    planned = [row for row in prior if targets_of(row)]
    ids = [row["iid"] for row in planned]
    assert len(planned) == len(calls) == 67 and set(ids) == calls.keys()
    assert sum(len(targets_of(row)) for row in planned) == 80
    assert M.S162.jload(CALLS / "sample.json")["targets"] == {
        row["iid"]: [list(key) for key in sorted(targets_of(row))] for row in planned}
    OUT.mkdir(parents=True, exist_ok=True)
    M.S153.freeze_file(OUT / "sample.json", {"ids": ids,
                       "188_score_sha256": M.S153.text_hash(source), "187_paths_sha256": M.S153.text_hash(call_path),
                       "script_sha256": M.S153.text_hash(Path(__file__)), "model_calls": 0})
    cases = OUT / "rows.jsonl"
    done = M.S153.clean_stage(cases, ids)
    cores = T.indexed(X.CORE)
    source_rows, _ = M.S162.frozen_stage(M.S163.OFFLINE, "inputs", list(cores))
    started = time.monotonic()
    uri = M.S140.P1.DB
    assert "mode=ro" in uri and "immutable=1" in uri
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for n, row in enumerate(planned, 1):
            iid = row["iid"]
            if iid in done:
                continue
            assert T.digest(M.S162.serial_file(M.S163.OFFLINE, iid).read_bytes()) == source_rows[iid]["packet_sha256"]
            raw = M.S162.load_packet(M.S163.OFFLINE, iid)
            orig = {}
            for card in cores[iid]["cand"]["B"]:
                orig.setdefault(X.key_of(card), card)
            assert raw["files"] == cores[iid]["files"]
            uncapped, closure, bound = inspect(db, raw, list(orig.values()))
            targets = targets_of(row)
            frozen = {family: set(map(tuple, keys)) & targets for family, keys in row["graph_reached"].items()}
            assert all(frozen[g] <= uncapped[g] for g in frozen)
            s0 = {tuple(chain[-1]) for chain in calls[iid]["reachable_targets"]["window"] if len(chain) - 1 <= 4}
            assert s0 <= targets
            views = {"menu": frozen, "all_pairs": uncapped, "full_traversal": closure, "call_graph_4h": {"C": s0}}
            hits = {stage: {g: sorted(reached & targets) for g, reached in graph.items()}
                    for stage, graph in views.items()}
            M.S140.append(cases, {"iid": iid, "targets": sorted(targets), "bound": sorted(targets & bound),
                                 "remaining_after_188": sorted(targets - set(map(tuple, row["multi"]["hits"]))),
                                 "reachable": hits})
            del raw, uncapped, closure, bound
            gc.collect()
            if n == 1 or n % 12 == 0 or n == len(planned):
                rss = M.memguard.check(M.RSS_LIMIT, iid)
                print(f"reachability {n}/{len(planned)} rss={rss:.0f} MiB pool_cache={len(M.S140.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-started:.1f}s", flush=True)
    result = T.rows(cases)
    assert len(result) == 67 and {r["iid"] for r in result} == set(ids)
    tally = {"outside_original": Counter(), "remaining_after_188": Counter()}
    for row in result:
        views = {stage: set().union(*(set(map(tuple, keys)) for keys in families.values()))
                 for stage, families in row["reachable"].items()}
        views["union_with_call_graph"] = views["full_traversal"] | views["call_graph_4h"]
        for scope, field in (("outside_original", "targets"), ("remaining_after_188", "remaining_after_188")):
            targets = set(map(tuple, row[field]))
            tally[scope].update(targets=len(targets), bound=len(targets & set(map(tuple, row["bound"]))))
            for stage, reached in views.items():
                tally[scope][stage] += len(targets & reached)
            for stage, families in row["reachable"].items():
                for family, keys in families.items():
                    tally[scope][f"{stage}_{family}"] += len(targets & set(map(tuple, keys)))
    assert tally["outside_original"]["menu"] == 9 and tally["outside_original"]["call_graph_4h"] == 17
    assert tally["remaining_after_188"]["targets"] == 72
    summary = {"cases": len(result), "reachability": tally, "model_calls": 0, "issue_executions": 0,
               "rows_sha256": M.S153.text_hash(cases)}
    M.S153.freeze_file(OUT / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
