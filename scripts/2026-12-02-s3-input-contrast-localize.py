"""Prepare frozen source windows, validate static traces and score paired nominations."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import time
import warnings
from collections import Counter
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s158_extraction", ROOT / "scripts/2026-12-02-s3-issue-input-extraction.py")
S158 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S158)
S156, S153, S140 = S158.S156, S158.S153, S158.S140
S155, S146, memguard = S156.S155, S156.S146, S156.memguard


def sample_ids(out):
    return S155.read(out / "sample.json")["ids"]


def source_stage(out, ids):
    windows = S155.original_windows()
    dest = out / "source/rows.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = S153.clean_stage(dest, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        package = dest.parent / f"{iid}.zip"
        if iid in done:
            if S155.digest(package) != done[iid]["source_sha256"]:
                raise ValueError(f"Source material changed: {iid}")
            continue
        world = None
        try:
            window = windows[iid]
            assert len(window) == 15
            world = S140.P1.P1World(iid, query_mode="single")
            content, blocks, graph = S155.source_graph(world, window)
            tmp = package.with_suffix(".tmp")
            with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
                archive.writestr("window.json", json.dumps({"files": window, "functions": blocks, "calls": graph}))
                for file, raw in content.items():
                    archive.writestr(f"code/{file}", raw)
            tmp.replace(package)
            S140.append(dest, {"iid": iid, "files": window, "snapshot_id": world.snapshot_id,
                              "source_sha256": S155.digest(package), "edges": len(graph)})
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        S153.progress("source", n, len(ids), iid, started)
    S153.freeze_file(dest.with_name("freeze.json"), {"tasks": len(ids), "rows_sha256": S153.text_hash(dest)})


def read_frozen(path, ids):
    rows = S153.clean_stage(path, ids)
    manifest = S155.read(path.with_name("freeze.json"))
    if set(rows) != set(ids) or S153.text_hash(path) != manifest["rows_sha256"]:
        raise ValueError(f"Missing or altered records: {path}")
    return rows


def quote_pairs(out, ids, frozen=True):
    path = out / "extraction/rows.jsonl"
    records = read_frozen(path, ids) if frozen else S153.clean_stage(path, ids)
    return {iid: r["pair"] for iid, r in records.items() if r["pair"]}


def show(out, ids, arm, iid):
    if arm == "B":
        pairs = quote_pairs(out, ids)
        read_frozen(out / "A/rows.jsonl", pairs)
    else:
        pairs = quote_pairs(out, ids, frozen=False)
    for key, pair in pairs.items():
        if iid is None or iid == key:
            visible = dict(pair) if arm == "B" else {k: pair[k] for k in ("entry", "entry_quote", "bad")}
            print(json.dumps({"iid": key, **visible}, ensure_ascii=False))


def validate_ref(meta, archive, ref):
    path = ref["path"]
    if not ref["explanation"] or path not in meta["files"]:
        raise ValueError(f"Missing source anchor: {ref}")
    lines = archive.read(f"code/{path}").decode().splitlines()
    lo, hi = ref["line"], ref["end_line"]
    if not 1 <= lo <= hi <= len(lines):
        raise ValueError(f"Source coordinates out of bounds: {ref}")
    if "function" in ref and not any(block["path"] == path and any(
            f["qname"] == ref["function"] and f["start"] <= lo <= hi <= f["end"] for f in block["members"])
            for block in meta["functions"]):
        raise ValueError(f"Evidence outside function: {ref}")


def freeze_nominations(out, ids, arm):
    pairs = quote_pairs(out, ids)
    source = read_frozen(out / "source/rows.jsonl", ids)
    if arm == "B":
        read_frozen(out / "A/rows.jsonl", pairs)
    path = out / arm / "rows.jsonl"
    if not pairs and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    rows = S153.clean_stage(path, pairs)
    if set(rows) != set(pairs):
        raise ValueError(f"Missing {arm} decisions: {sorted(set(pairs) - set(rows))}")
    for iid, r in rows.items():
        if r["proposal"] is None and not r["unknown"]:
            raise ValueError(f"Missing unknown reason: {iid}")
        if arm == "B" and (not isinstance(r["observed_pair"], bool) or
                not r["observed_pair"] and (r["entry"] or r["behavior_bound"] or r["proposal"])):
            raise ValueError(f"Invalid semantic eligibility: {iid}")
        if r["proposal"] is not None and (not r["entry"] or not r["behavior_bound"] or not r["evidence"]):
            raise ValueError(f"Proposal lacks a bound pathway: {iid}")
        if r["proposal"] is not None and arm == "B" and not r.get("other_outcome"):
            raise ValueError(f"Missing second outcome: {iid}")
        file = out / "source" / f"{iid}.zip"
        if source[iid]["source_sha256"] != S155.digest(file):
            raise ValueError(f"Source material changed: {iid}")
        with ZipFile(file) as archive:
            meta = json.loads(archive.read("window.json"))
            for ref in [r["entry"], r["proposal"], *r["evidence"]]:
                if ref is not None:
                    validate_ref(meta, archive, ref)
    manifest = {"arm": arm, "tasks": len(rows), "rows_sha256": S153.text_hash(path),
                "extraction_sha256": S153.text_hash(out / "extraction/rows.jsonl"),
                "source_sha256": S153.text_hash(out / "source/rows.jsonl"),
                "entry_bound": sum(r["entry"] is not None for r in rows.values()),
                "behavior_bound": sum(r["behavior_bound"] for r in rows.values()),
                "nominated": sum(r["proposal"] is not None for r in rows.values())}
    if arm == "B":
        manifest["A_sha256"] = S153.text_hash(out / "A/rows.jsonl")
        manifest["genuine_pairs"] = sum(r["observed_pair"] for r in rows.values())
    S153.freeze_file(path.with_name("freeze.json"), manifest)
    print(json.dumps(manifest), flush=True)


def key(ref):
    return (ref["path"], ref["function"]) if ref is not None else None


def score(out, ids):
    accepted = quote_pairs(out, ids)
    arms = {arm: read_frozen(out / arm / "rows.jsonl", accepted) for arm in ("A", "B")}
    evidence = read_frozen(out / "source/rows.jsonl", ids)
    freeze_b = S155.read(out / "B/freeze.json")
    assert freeze_b["A_sha256"] == S153.text_hash(out / "A/rows.jsonl")
    for arm in arms:
        frozen = S155.read(out / arm / "freeze.json")
        assert frozen["source_sha256"] == S153.text_hash(out / "source/rows.jsonl")
        assert frozen["extraction_sha256"] == S153.text_hash(out / "extraction/rows.jsonl")
    history = {r["iid"]: r for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in evidence}
    eligible = {iid for iid, row in arms["B"].items() if row["observed_pair"]}
    nominations = {iid: {arm: key(arms[arm][iid]["proposal"]) if iid in eligible else None
                         for arm in arms} for iid in ids}
    affected = {iid for iid, ns in nominations.items() if any(ns.values())}
    hashes = {r["iid"]: r["prompt_sha256"] for r in S153.jsonl(S153.HISTORY / "requests.jsonl")
              if r["iid"] in affected and r["stage"] == "A" and r["status"] == "ok"}
    gold = S140.S.E.load_gold(set(ids))
    issues = S153.load_issues(ids)
    dest = out / "rows.jsonl"
    done = S153.clean_stage(dest, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        old = history[iid]
        hit = old["arms"]["A"]["hits"]["10"]
        counts = dict.fromkeys((*arms, "original"), hit)
        outputs = None
        diffs = {ref: {p: [] for p in ("gain", "loss")} for ref in ("A", "original")}
        if iid in affected:
            window, kept = S156.rebind_127(iid, issues[iid], evidence[iid]["files"], old, hashes[iid])
            assert all(k in window for k in nominations[iid].values() if k is not None)
            targets = set(gold[iid]["targets"])
            outputs = {arm: S156.prepend(kept, value) for arm, value in nominations[iid].items()}
            outputs["original"] = kept
            hits = {k: set(v) & targets for k, v in outputs.items()}
            assert len(hits["original"]) == hit
            counts = {k: len(v) for k, v in hits.items()}
            for ref in diffs:
                diffs[ref] = {"gain": sorted(hits["B"] - hits[ref]), "loss": sorted(hits[ref] - hits["B"])}
        S140.append(dest, {"iid": iid, "quoted_pair": iid in accepted, "observed_pair": iid in eligible,
                          "nominations": nominations[iid], "outputs": outputs, "hits": counts, "B_vs": diffs})
        S153.progress("score", n, len(ids), iid, started)
    rows = list(S153.jsonl(dest))
    contrast = {ref: {k: sum(len(r["B_vs"][ref][k]) for r in rows) for k in ("gain", "loss")}
                for ref in ("A", "original")}
    for row in contrast.values():
        row["net"] = row["gain"] - row["loss"]
    summary = {"tasks": len(rows), "issue_executions": 0,
               "extraction": S155.read(out / "extraction/freeze.json"),
               "observed_pairs": len(eligible),
               "entry_bound": {arm: sum(arms[arm][iid]["entry"] is not None for iid in eligible) for arm in arms},
               "behavior_bound": {arm: sum(arms[arm][iid]["behavior_bound"] for iid in eligible) for arm in arms},
               "nominated": {arm: sum(r["nominations"][arm] is not None for r in rows) for arm in arms},
               "real_nomination_changes": sum(r["nominations"]["A"] != r["nominations"]["B"] for r in rows),
               "hits": {arm: sum(r["hits"][arm] for r in rows) for arm in (*arms, "original")},
               "B_vs": contrast, "B_gain_cases": [r["iid"] for r in rows if any(d["gain"] for d in r["B_vs"].values())],
               "repository_pairs": dict(Counter(iid.split("__")[0] for iid in eligible))}
    S153.freeze_file(out / "summary.json", summary)
    print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    stages = parser.add_subparsers(dest="stage", required=True)
    for action in ("source", "score"):
        stages.add_parser(action)
    freeze = stages.add_parser("freeze")
    freeze.add_argument("arm", choices=("A", "B"))
    display = stages.add_parser("show")
    display.add_argument("arm", choices=("A", "B"))
    display.add_argument("--iid")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out, ids = args.outdir, sample_ids(args.outdir)
    if args.stage == "source":
        source_stage(out, ids)
    elif args.stage == "show":
        show(out, ids, args.arm, args.iid)
    elif args.stage == "freeze":
        freeze_nominations(out, ids, args.arm)
    else:
        score(out, ids)


if __name__ == "__main__":
    main()
