"""Prepare blind source packs, freeze 155 nominations and reviews, then score."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import random
import re
import time
import warnings
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s154", ROOT / "scripts/2026-12-01-s3-value-use-requirements.py")
S154 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S154)
S147, S153, S146, S140 = S154.S147, S154.S153, S154.S146, S154.S140
memguard = S154.memguard
EXPERIMENT = "155-s3-behavior-difference"
PRIOR_SAMPLE = (S154.S142.RUNS / "154-s3-value-use-requirements"
                / "20261201T183600-offline/sample.json")
DEVELOPMENT = "sympy__sympy-23262"
SEED = 20261201
COUNT = 24


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def original_windows():
    return {row["iid"]: list(dict.fromkeys(row["s1_10"] + row["extra"]))
            for row in S153.jsonl(S154.S127.SOURCE)}


def load_sample(out):
    return read(out / "sample.json")["ids"]


def source_graph(world, files):
    content = {path: world.content[path] for path in files}
    blocks, next_id = [], 1
    for path in files:
        units = sorted(world.units_by_path.get(path, []), key=lambda m: (
            m["start_line"], m["end_line"], m["qualified_name"]))
        members = [{"id": i, "qname": unit["qualified_name"], "start": unit["start_line"],
                    "end": unit["end_line"]} for i, unit in enumerate(units, next_id)]
        next_id += len(members)
        blocks.append({"path": path, "members": members})
    calls = S147.Calls({"blocks": blocks}, content)
    edges = []
    for caller in calls.source.members:
        outgoing, _ = calls.from_anchor(caller)
        edges.extend({"caller": edge["caller"], "callee": edge["callee"],
                      "line": edge["call"]["line"], "symbol": edge["symbol"]} for edge in outgoing)
    return content, blocks, edges


def prepare(out):
    (out / "material").mkdir(parents=True, exist_ok=True)
    windows = original_windows()
    issues = S153.load_issues(windows)
    prior = read(PRIOR_SAMPLE)
    excluded = {prior["sample_only"], DEVELOPMENT, *(iid for ids in prior["strata"].values() for iid in ids)}
    pool = sorted(iid for iid, issue in issues.items() if iid not in excluded and not S154.STACK.search(issue))
    ids = sorted(random.Random(SEED).sample(pool, COUNT))
    S153.freeze_file(out / "sample.json", {"seed": SEED, "ids": ids, "pool_count": len(pool),
                       "exclusions": sorted(excluded), "issues_sha256": {iid: S146.sha(issues[iid]) for iid in ids}})
    S153.freeze_file(out / "rules.json", {"sha256": {str(p.relative_to(ROOT)): S153.text_hash(p) for p in (
        Path(__file__).resolve(), ROOT / "experiments" / EXPERIMENT / "README.md",
        ROOT / "scripts/2026-11-30-s3-decision-dependencies.py",
        ROOT / "scripts/2026-12-01-s3-value-use-requirements.py")}})
    path = out / "material" / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        package = out / "material" / f"{iid}.zip"
        if iid in done:
            if digest(package) != done[iid]["zip_sha256"]:
                raise ValueError(f"Changed material for {iid}")
            continue
        world = None
        try:
            files = windows[iid]
            world = S140.P1.P1World(iid, query_mode="single")
            content, blocks, edges = source_graph(world, files)
            meta = {"iid": iid, "snapshot_id": world.snapshot_id, "files": files,
                    "functions_by_file": blocks, "static_calls": edges}
            temporary = package.with_suffix(".tmp")
            with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
                archive.writestr("issue.txt", issues[iid])
                archive.writestr("window.json", S154.S142.dump(meta))
                for file, source in content.items():
                    archive.writestr(f"source/{file}", source)
            temporary.replace(package)
            S140.append(path, {"iid": iid, "snapshot_id": world.snapshot_id, "files": files,
                              "functions": sum(len(b["members"]) for b in blocks),
                              "static_calls": len(edges), "zip_sha256": digest(package)})
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        S153.progress("material", n, len(ids), iid, started)
    S153.freeze_file(path.with_name("freeze.json"), {"rows_sha256": digest(path), "tasks": COUNT})


def show(out, args):
    ids = [args.iid] if args.iid else load_sample(out)
    for iid in ids:
        with ZipFile(out / "material" / f"{iid}.zip") as archive:
            if args.file:
                source = archive.read(f"source/{args.file}").decode().splitlines()
                for n, line in enumerate(source, 1):
                    if (args.start is None or n >= args.start) and (args.end is None or n <= args.end):
                        print(f"{n}: {line}")
                continue
            meta = json.loads(archive.read("window.json"))
            if args.search:
                pattern = re.compile(args.search, re.I)
                for file in meta["files"]:
                    for n, line in enumerate(archive.read(f"source/{file}").decode().splitlines(), 1):
                        if pattern.search(line):
                            print(f"{file}:{n}: {line.strip()}")
                continue
            print(f"\n===== {iid} =====\n" + "\n".join(meta["files"]))
            print(archive.read("issue.txt").decode().strip())


def frozen_rows(path, ids):
    rows = S153.clean_stage(path, ids)
    frozen = read(path.with_name("freeze.json"))
    if set(rows) != set(ids) or frozen["rows_sha256"] != digest(path):
        raise ValueError(f"Incomplete or altered stage: {path}")
    return rows


def nominate(out):
    ids = load_sample(out)
    materials = frozen_rows(out / "material/rows.jsonl", ids)
    path = out / "nominations/rows.jsonl"
    rows = S153.clean_stage(path, ids)
    if set(rows) != set(ids):
        raise ValueError(f"Missing nominations: {sorted(set(ids) - set(rows))}")
    count = 0
    for iid, row in rows.items():
        if row["proposal"] is None:
            if not row["unknown"]:
                raise ValueError(f"Missing unknown reason for {iid}")
            continue
        package = out / "material" / f"{iid}.zip"
        if digest(package) != materials[iid]["zip_sha256"]:
            raise ValueError(f"Changed material for {iid}")
        with ZipFile(package) as archive:
            issue = archive.read("issue.txt").decode().replace("\r\n", "\n")
            meta = json.loads(archive.read("window.json"))
            if not all(q and q in issue for q in row["issue_quotes"]) or not row["issue_quotes"]:
                raise ValueError(f"Issue quote does not match for {iid}")
            proposal = row["proposal"]
            refs = [proposal, *row["chain"]]
            if not row["chain"] or not all(ref["detail"] for ref in refs):
                raise ValueError(f"Missing propagation reasoning for {iid}")
            for ref in refs:
                file = ref["path"]
                lines = archive.read(f"source/{file}").decode().splitlines()
                if file not in meta["files"] or not 1 <= ref["line"] <= ref["end_line"] <= len(lines):
                    raise ValueError(f"Source reference out of bounds for {iid}: {ref}")
            functions = {(b["path"], m["qname"], m["start"], m["end"])
                         for b in meta["functions_by_file"] for m in b["members"]}
            if not any(p == proposal["path"] and q == proposal["function"]
                       and lo <= proposal["line"] <= proposal["end_line"] <= hi
                       for p, q, lo, hi in functions):
                raise ValueError(f"Proposal statement outside named function for {iid}")
        count += 1
    S153.freeze_file(path.with_name("freeze.json"), {"rows_sha256": digest(path), "tasks": COUNT,
                      "proposals": count, "unknown": COUNT - count, "analyst": "Codex"})
    print(f"nominations frozen: {count} proposals, {COUNT-count} unknown")


def review(out, decisions):
    ids = load_sample(out)
    nominations = frozen_rows(out / "nominations/rows.jsonl", ids)
    proposals = {iid for iid, r in nominations.items() if r["proposal"] is not None}
    ratings = S153.clean_stage(decisions, proposals)
    reviewers = {r.get("reviewer") for r in ratings.values()}
    if (set(ratings) != proposals or any(not who or who.casefold() == "codex" for who in reviewers)
            or any(r["verdict"] not in {"accept", "reject", "unknown"} or not r["reason"].strip()
                   for r in ratings.values())):
        raise ValueError("Each submitted chain requires a separate reviewer's verdict and reason")
    path = out / "review/rows.jsonl"
    done = S153.clean_stage(path, proposals)
    for iid in sorted(proposals):
        if iid in done:
            if done[iid] != ratings[iid]:
                raise ValueError(f"Changed frozen review for {iid}")
        else:
            S140.append(path, ratings[iid])
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    S153.freeze_file(path.with_name("freeze.json"), {"rows_sha256": digest(path),
                      "nominations_sha256": digest(out / "nominations/rows.jsonl"), "reviewed": len(proposals)})


def score(out):
    ids = load_sample(out)
    nominations = frozen_rows(out / "nominations/rows.jsonl", ids)
    submitted = {iid for iid, r in nominations.items() if r["proposal"] is not None}
    reviews = frozen_rows(out / "review/rows.jsonl", submitted)
    if read(out / "review/freeze.json")["nominations_sha256"] != digest(out / "nominations/rows.jsonl"):
        raise ValueError("Review belongs to a different nomination freeze")
    gold = S140.S.E.load_gold(set(ids))
    history = {r["iid"]: r for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in submitted}
    hashes = {r["iid"]: r["prompt_sha256"] for r in S153.jsonl(S153.HISTORY / "requests.jsonl")
              if r["iid"] in submitted and r["stage"] == "A" and r["status"] == "ok"}
    issues = S153.load_issues(ids)
    windows = original_windows()
    dest = out / "rows.jsonl"
    done = S153.clean_stage(dest, ids)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        proposal = nominations[iid]["proposal"]
        rating = reviews.get(iid)
        row = {"iid": iid, "proposal": proposal, "review": rating, "issue_named": None,
               "in_127": None, "in_gold": None, "primary_hit": False,
               "unknown": nominations[iid].get("unknown")}
        if proposal is not None:
            world = None
            try:
                original = history[iid]
                kept = original["arms"]["A"]["picks"]
                files = windows[iid]
                world = S140.P1.P1World(iid, query_mode="single")
                task = S146.task_for_holdout(iid, world, {"n_func": original["n_func"],
                    "budget": original["per_func_tok"], "kept": kept}, hashes[iid],
                    {"s1_10": files[:10], "extra": files[10:]}, S140.P0.tokenize_text(issues[iid]), issues[iid])
                keys = {m["id"]: (b["path"], m["qname"]) for b in task["blocks"] for m in b["members"]}
                key = (proposal["path"], proposal["function"])
                row.update(issue_named=S154.names_issue(issues[iid], key),
                           in_127=key in {keys[i] for i in kept},
                           in_gold=key in set(gold[iid]["targets"]))
                row["primary_hit"] = (rating["verdict"] == "accept" and not row["issue_named"]
                                      and not row["in_127"] and row["in_gold"])
            finally:
                if world is not None:
                    world.close()
                del world
                gc.collect()
        S140.append(dest, row)
        S153.progress("score", n, len(ids), iid, started)
    rows = list(S153.jsonl(dest))
    result = {"tasks": len(rows), "model_calls": 0, "proposals": len(submitted),
              "initial_unknown": len(rows) - len(submitted),
              "review_counts": {v: sum(r["verdict"] == v for r in reviews.values())
                               for v in ("accept", "reject", "unknown")},
              "accepted_outside_gold": sum(r["review"] is not None and r["review"]["verdict"] == "accept"
                                           and not r["in_gold"] for r in rows),
              "primary_hits": sum(r["primary_hit"] for r in rows)}
    S153.freeze_file(out / "summary.json", result)
    print(S154.S142.dump(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "nominate", "score"):
        actions.add_parser(action)
    actions.add_parser("review").add_argument("decisions", type=Path)
    viewer = actions.add_parser("show")
    viewer.add_argument("--iid")
    viewer.add_argument("--file")
    viewer.add_argument("--search")
    viewer.add_argument("--start", type=int)
    viewer.add_argument("--end", type=int)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    if args.action in {"prepare", "score"}:
        memguard.watch(S140.S.RSS_LIMIT)
    if args.action == "show":
        show(args.outdir, args)
    elif args.action == "review":
        review(args.outdir, args.decisions)
    else:
        {"prepare": prepare, "nominate": nominate, "score": score}[args.action](args.outdir)


if __name__ == "__main__":
    main()
