"""Check reachability under the same heuristic call edges as experiment 179."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import time
import warnings
from collections import Counter
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "cross_window_chains", Path(__file__).with_name("2026-12-05-s3-cross-window-chains.py"))
X = importlib.util.module_from_spec(spec)
spec.loader.exec_module(X)
T, S162, S140, S153 = X.T, X.S162, X.S140, X.S153
GRAPH = X.S174.GRAPH


class HeuristicCalls:
    def __init__(self, world):
        self.graph = GRAPH.StructGraph(world)
        self.allowed = {p for p in world.paths if not S140.P0._is_test_path(p)}
        self.edges = {}

    def following(self, key):
        if key not in self.edges:
            targets = sorted(X.S174.current_edges(self.graph, key, self.allowed))
            self.edges[key] = [{"to": target} for target in targets]
        return self.edges[key]


def paths(world, seeds, window):
    calls = HeuristicCalls(world)
    reached = {"window": {}, "outside": {}}
    for _, chain, _, crossed in X.search(seeds, window, calls):
        covered = reached["outside" if crossed else "window"]
        target = chain[-1]
        if target not in covered or len(chain) < len(covered[target]):
            covered[target] = chain
    return reached


def run(out):
    prepared = T.indexed(out / "prepare/rows.jsonl")
    assert S153.text_hash(out / "prepare/rows.jsonl") == (
        S162.jload(out / "prepare/freeze.json")["rows_sha256"])
    revised = S162.R159.frozen_gold(S162.REF159)
    work = out / "s0-sensitivity"
    work.mkdir(exist_ok=True)
    planned = {}
    for iid, row in prepared.items():
        packet = X.checked_packet(out, row)
        assert packet["snapshot_id"] == revised[iid]["snapshot_id"]
        base = {X.key_of(c) for c in packet["originals"]}
        targets = {tuple(key) for key in revised[iid]["targets"] if key[0] in packet["files"]} - base
        if targets:
            planned[iid] = sorted(targets)
    assert len(planned) == 67 and sum(map(len, planned.values())) == 80
    S153.freeze_file(work / "sample.json", {"ids": list(planned), "targets": json.loads(T.compact(planned)),
                    "same_seeds_as_187": True, "max_hops": list(X.DEPTHS),
                    "script_sha256": S153.text_hash(Path(__file__)),
                    "model_requests": 0})
    path = work / "rows.jsonl"
    done = S153.clean_stage(path, list(planned))
    start = time.monotonic()
    for n, (iid, targets) in enumerate(planned.items(), 1):
        if iid in done:
            continue
        packet = X.checked_packet(out, prepared[iid])
        world = S140.P1.P1World(iid, query_mode="single")
        try:
            assert world.snapshot_id == packet["snapshot_id"]
            found = paths(world, list(map(tuple, packet["seeds"])), set(packet["files"]))
            hits = {a: [v for key, v in results.items() if key in targets]
                    for a, results in found.items()}
            S140.append(path, {"iid": iid, "reachable_targets": hits})
        finally:
            world.close()
            GRAPH._load_snapshot_payload.cache_clear()
            GRAPH._load_class_units.cache_clear()
            del world
            gc.collect()
        if n == 1 or n % 10 == 0 or n == len(planned):
            rss = X.memguard.check(X.RSS_LIMIT, iid)
            print(f"S0 replay {n}/{len(planned)} RSS={rss:.0f} MiB "
                  f"cache={len(S140.P0.Pool._cache)} elapsed={time.monotonic() - start:.1f}s", flush=True)
    rows = T.indexed(path)
    assert list(rows) == list(planned)
    counts = {str(d): Counter() for d in X.DEPTHS}
    for row in rows.values():
        for depth, count in counts.items():
            window, outside = ({tuple(p[-1]) for p in row["reachable_targets"][arm] if len(p) - 1 <= int(depth)}
                               for arm in ("window", "outside"))
            count.update(window=len(window), bridge=len(window | outside),
                         bridge_only=len(outside - window), tasks_with_bridge_only=bool(outside - window))
    report = {"cases": len(rows), "targets": sum(map(len, planned.values())), "reach": counts,
              "rows_sha256": S153.text_hash(path), "model_requests": 0, "issue_executions": 0}
    S153.freeze_file(work / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    X.memguard.watch(X.RSS_LIMIT)
    run(parser.parse_args().outdir)
