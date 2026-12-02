"""Recover both 127 lists from frozen IDs and verify both original prompts."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import math
import time
import warnings
from collections import Counter
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s159", ROOT / "scripts/2026-12-02-s3-gold-audit.py")
S159 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S159)
S156, S153, S146, S140 = S159.S156, S159.S153, S159.S146, S159.S140
S155, S127 = S156.S155, S156.S154.S127
memguard = S159.memguard
ARMS = ("A", "B")


def frozen_gold(out):
    path = out / "gold/rows.jsonl"
    freeze = S155.read(path.with_name("freeze.json"))
    rows = S153.indexed(path)
    assert len(rows) == freeze["tasks"] == 299 and S153.text_hash(path) == freeze["rows_sha256"]
    return rows


@lru_cache(maxsize=768)
def file_functions(content, units):
    offsets, flat = [0], []
    for line in content.splitlines():
        flat.extend(S140.P0.tokenize_text(line))
        offsets.append(len(flat))
    if not flat:
        return (), Counter(), 0
    entries, df, total = [], Counter(), 0
    for qname, lo, hi in units:
        name = S140.P0.tokenize_text(qname)
        start = offsets[min(max(lo - 1, 0), len(offsets) - 1)]
        end = offsets[min(max(hi, 0), len(offsets) - 1)]
        freqs = Counter(name * 2 + flat[start:end])
        length = len(name) * 2 + end - start
        if not length:
            continue
        df.update(freqs.keys())
        total += length
        entries.append((qname, lo, hi, length, freqs))
    return entries, df, total


def fast_window(world, files, terms):
    """Compute the same function BM25, discarding postings outside the frozen file window."""
    qset = set(terms)
    population = total = 0
    df = dict.fromkeys(qset, 0)
    candidates = []
    for path, raw_units in world.units_by_path.items():
        content = world.content.get(path)
        if not content:
            continue
        units = tuple((m.get("qualified_name") or m.get("symbol") or "", m["start_line"], m["end_line"])
                      for m in raw_units if m.get("start_line") and m.get("end_line"))
        entries, by_term, tokens = file_functions(content, units)
        population += len(entries)
        total += tokens
        for t in qset:
            df[t] += by_term.get(t, 0)
        if path in files and not S140.P0._is_test_path(path):
            candidates.extend((path, *entry) for entry in entries)
    avgdl = total / population if population else 1.0
    idf = {t: math.log(1 + (population-n+.5)/(n+.5)) for t, n in df.items() if n}
    ranking = []
    for path, qname, lo, hi, length, freqs in candidates:
        score = 0.0
        for term in qset:
            tf = freqs.get(term)
            if tf:
                score += idf[term] * (tf * (1.2 + 1)) / (tf + 1.2 * (1 - .75 + .75 * length / avgdl))
        ranking.append((score, path, qname, lo, hi))
    return [{"path": path, "qname": name, "start": lo, "end": hi} for _, path, name, lo, hi in
            sorted(ranking, key=lambda r: (-r[0], r[1], r[2]))]


class WindowSource:
    def __init__(self, world, files):
        self.lines = {path: world.content[path].splitlines() for path in files}

    def read_lines(self, path, start, end):
        return "\n".join(self.lines[path][max(start-1, 0):end])


original_facts = S127.facts_for


@lru_cache(maxsize=12000)
def unranked_facts(source):
    return tuple((line, kind, fact, frozenset(S140.P0.tokenize_text(fact)))
                 for line, kind, fact in original_facts(source, 1, set()))


def cached_facts(source, start, qset):
    return [(start + line - 1, kind, fact) for line, kind, fact, _ in sorted(
        unranked_facts(source), key=lambda r: (not bool(r[3] & qset), r[0]))]


def original_window(world, files, terms, issue):
    world.build(terms, q_text=issue)
    meta, _, bm25 = world._p0.fn_index
    scores = bm25.score_query(terms)
    indices = [i for i, m in enumerate(meta) if m["path"] in files and not S140.P0._is_test_path(m["path"])]
    return [meta[i] for i in sorted(indices, key=lambda i: (-scores[i], meta[i]["path"], meta[i]["qname"]))]


def prompts(meta, source, terms, issue, budget):
    indices = list(range(len(meta)))
    heads = S127.heads_for(meta, indices, source)
    qset = set(terms)
    return {arm: S146.sha(S127.build_prompt(issue, S127.render_arm(meta, indices, source, qset, budget, arm, heads=heads)[0]))
            for arm in ARMS}


def replay(out, limit=None):
    gold = frozen_gold(out)
    ids = sorted(gold)[:limit]
    issues = S153.load_issues(gold)
    windows = S155.original_windows()
    history = S153.indexed(S153.HISTORY / "rows.jsonl")
    prior = S140.S.E.load_gold(set(gold))
    recorded = {}
    for r in S153.jsonl(S153.HISTORY / "requests.jsonl"):
        if r["status"] == "ok":
            k = (r["iid"], r["stage"])
            if k in recorded and recorded[k] != r["prompt_sha256"]:
                raise ValueError(f"Conflicting original prompt hashes {k}")
            recorded[k] = r["prompt_sha256"]
    assert set(history) == set(windows) == set(gold) and len(recorded) == 598
    path = out / "replay/rows.jsonl"
    done = S153.clean_stage(path, gold)
    started = time.monotonic()
    S127.facts_for = cached_facts
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        world = source = None
        try:
            issue = issues[iid]
            terms = S140.P0.tokenize_text(issue)
            files = set(windows[iid])
            wrow = history[iid]
            expected = {arm: recorded[(iid, arm)] for arm in ARMS}
            world = S140.P1.P1World(iid, query_mode="single")
            assert world.snapshot_id == gold[iid]["snapshot_id"]
            source = WindowSource(world, files)
            meta = fast_window(world, files, terms)
            hashes = prompts(meta, source, terms, issue, wrow["per_func_tok"])
            method = "same_bm25_on_frozen_window"
            if hashes != expected:
                meta = original_window(world, files, terms, issue)
                hashes = prompts(meta, source, terms, issue, wrow["per_func_tok"])
                method = "original_pool"
            if hashes != expected or len(meta) != wrow["n_func"]:
                raise ValueError(f"Prompt reconstruction mismatch {iid}: {hashes} / {expected}")
            keys = [(m["path"], m["qname"]) for m in meta]
            allowed = set(keys)
            old, new = set(prior[iid]["targets"]), {tuple(k) for k in gold[iid]["targets"]}
            picks = {arm: [keys[id_ - 1] for id_ in wrow["arms"][arm]["picks"][:10]] for arm in ARMS}
            for arm in ARMS:
                expected_hits = wrow["arms"][arm]["hits"]["10"]
                assert sum(k in old for k in picks[arm]) == expected_hits, (iid, arm, picks[arm])
            S140.append(path, {"iid": iid, "snapshot_id": world.snapshot_id, "method": method, "files": windows[iid],
                              "window_members": len(keys), "window_order_sha256": S146.sha(json.dumps(keys, ensure_ascii=False)),
                              "prompt_sha256": hashes, "picks": picks, "old_targets_window": sorted(old & allowed),
                              "new_targets_window": sorted(new & allowed)})
        finally:
            if world is not None:
                world.close()
            del world, source
            if memguard.rss_mb() > 1000:
                file_functions.cache_clear()
                unranked_facts.cache_clear()
            gc.collect()
        S153.progress("replay127", n, len(ids), iid, started)
    rows = S153.clean_stage(path, gold)
    if limit is None:
        assert set(rows) == set(gold)
        S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(rows), "rows_sha256": S153.text_hash(path),
                         "gold_sha256": S153.text_hash(out / "gold/rows.jsonl"), "both_prompt_hashes_verified": len(rows),
                         "reconstruction_methods": dict(Counter(r["method"] for r in rows.values()))})
    print(f"127 lists decoded for {len(rows)} cases", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    replay(args.outdir, args.limit)


if __name__ == "__main__":
    main()
