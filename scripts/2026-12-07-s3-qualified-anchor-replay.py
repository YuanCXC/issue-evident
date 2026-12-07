"""Recheck saved inspection plans with the full Python attribute spelling."""
from __future__ import annotations

import argparse
import ast
import json
import keyword
import re
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import runpy


M = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-role-directed-inspection.py")))
E, X, P, F, R, S = (M[key] for key in ("E", "X", "P", "F", "R", "S"))
EXP = "204-s3-qualified-anchor-replay"
QUALIFIED = re.compile(r"\b[^\W\d]\w*(?:\.[^\W\d]\w*)*\b")


def valid_anchor(value):
    return all(part.isidentifier() and not keyword.iskeyword(part) for part in value.split("."))


def decode(reply, references):
    checks = []
    for item in F.load_response(reply, "checks")[:X.MAX_CHECKS]:
        if not isinstance(item, dict) or any(not isinstance(item.get(key, ""), str) for key in M["FIELDS"]):
            continue
        check = {key: item.get(key, "").strip()[:200] for key in M["FIELDS"]}
        anchor = check["anchor"].strip("`")
        role = check["role"].lower()
        if not valid_anchor(anchor) or role not in M["ROLES"]:
            continue
        reference = references.get(check["ref"], {})
        description = reference.get("when", "") + " " + reference.get("effect", "")
        visible = QUALIFIED.findall(description) if "." in anchor else M["names"](description)
        check.update(anchor=anchor, role=role, scope=check["scope"] or "index",
                     source_path=reference.get("path", ""), source_symbol=reference.get("symbol", ""),
                     visible_anchor=anchor in visible)
        if check not in checks:
            checks.append(check)
    return checks


def qualified_names(node, writes=False):
    found = set()
    for part in E.EV.lexical(node):
        if isinstance(part, (ast.Name, ast.Attribute)) and (not writes or isinstance(part.ctx, ast.Store)):
            name = E.EV.name_of(part)
            found.add(part.attr if isinstance(part, ast.Attribute) else part.id)
            if name:
                found.add(name)
        elif isinstance(part, ast.keyword) and not writes and part.arg:
            found.add(part.arg)
    return found


def operations(function, qname):
    role, first, last, parameters = next(M["operations"](function))
    yield role, first, last, parameters | {qname}
    simple = {ast.Call: "call", ast.Return: "return", ast.Raise: "raise"}
    for statement in function.body:
        for node in E.EV.lexical(statement):
            if isinstance(node, (ast.If, ast.IfExp, ast.While, ast.Assert)):
                test = node.test
                yield "guard", test.lineno, test.end_lineno, qualified_names(test)
            elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                yield "assign", node.lineno, node.end_lineno, set().union(
                    *(qualified_names(target, writes=True) for target in targets))
            elif type(node) in simple:
                yield simple[type(node)], node.lineno, node.end_lineno, qualified_names(node)


def lookup(db, case, checks, paths):
    wanted = {(check["anchor"], check["role"]) for check in checks}
    postings = defaultdict(list)
    if not wanted:
        return postings, {}
    sources = R.S163.sources_for(db, case["snapshot_id"], sorted(paths))
    defined = {path: R.definitions(text) for path, text in sources.items()}
    for index, card in enumerate(case["library"][:len(case["bound"])]):
        path, qname = card["key"]
        positions = card["source_lines"]
        candidates = [fn for fn in defined.get(path, {}).get(qname, ())
                      if fn.lineno <= min(positions) and max(positions) <= fn.end_lineno]
        if len(candidates) != 1:
            continue
        for role, first, last, identifiers in operations(candidates[0], qname):
            for name in identifiers:
                if (name, role) in wanted:
                    postings[name, role].append((index, first, last))
    return postings, {path: text.splitlines() for path, text in sources.items()}


def execute_case(db, case, checks):
    search = X.Search(case)
    scopes = [M["destinations"](search.paths, check) for check in checks]
    paths = {path for scope, _ in scopes for path in scope}
    postings, lines = lookup(db, case, checks, paths)
    original = P.visibility(case, case["fallback"])
    start = len(case["library"])
    overlay, lexical, ranked, evidence = {}, [], [], []
    for check, (scope, status) in zip(checks, scopes):
        query = {"path": "", "when": check["anchor"], "effect": check["detail"], "symbol": check["symbol"]}
        prose = [index for index in search.rank(query, coupled=True)[0]
                 if case["library"][index]["key"][0] in scope]
        with_role, details = M["role_rank"](case, search, check, scope, prose, postings, lines, original, overlay)
        lexical.append(prose)
        ranked.append(with_role)
        evidence.append({"scope": status, **details})
    tables = {"lexical": X.pack(case, lexical)["keep"], "role": X.pack(case, ranked)["keep"]}
    width = len(case["fallback"]) + X.EXTRAS
    assert all(len(table) == len(P.visibility(case, table)) == width for table in tables.values())
    return {"tables": tables, "evidence": evidence, "extra": case["library"][start:]}


def inputs(source, batch):
    manifest, prompts = M["checked"](source)
    stages = ("sample", "remaining") if batch == "all" else ("sample",)
    requests, existing = {}, {}
    for stage in stages:
        replies = X.frozen_rows(source / stage, "plan")
        events = R.read_jsonl(source / stage / "requests.jsonl", "request_id")
        assert existing.keys().isdisjoint(replies)
        existing.update(replies)
        for iid, row in replies.items():
            event = events[row["request_id"]]
            assert event["iid"] == iid and event["prompt_sha256"] == prompts[iid]["prompt_sha256"]
            requests[iid] = event
    assert len(requests) == len(manifest["ids"] if batch == "all" else manifest["sample"])
    return prompts, existing, requests


def replay(source, dest, batch):
    prompts, original, requests = inputs(source, batch)
    R.freeze_json(dest / "manifest.json", {"experiment": EXP, "source": source.name,
        "script_sha256": P.file_hash(Path(__file__)), "planner_sha256": P.file_hash(Path(M["__file__"])),
        "inputs_sha256": P.file_hash(source / "inputs.jsonl"), "batch": batch,
        "requests": {name: P.file_hash(source / name / "requests.jsonl") for name in
                     (("sample", "remaining") if batch == "all" else ("sample",))},
        "ids": sorted(requests), "model": S.MODEL, "new_model_requests": 0, "issue_executions": 0})
    index = R.read_jsonl(P.SOURCE / "rows.jsonl")
    rows_file = dest / "rows.jsonl"
    done = R.read_jsonl(rows_file)
    assert done.keys() <= requests.keys()
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((i for i in sorted(requests) if i not in done), len(done) + 1):
            packet = F.read_case(source, iid, prompts)
            checks = decode(requests[iid], packet["references"])
            assert M["decode"](requests[iid], packet["references"]) == original[iid]["checks"]
            case = P.source_case(iid, index)
            result = execute_case(db, case, checks)
            S.append(rows_file, {"iid": iid, "checks": checks, **result})
            if n % 25 == 0 or n == len(requests):
                M["log"]("qualified", n, len(requests), iid, start)
    assert R.read_jsonl(rows_file).keys() == requests.keys()
    R.freeze_json(dest / "rows-freeze.json", {"tasks": len(requests), "rows_sha256": P.file_hash(rows_file)})


def score(source, dest, batch):
    rows = X.frozen_rows(dest, "rows")
    index = R.read_jsonl(P.SOURCE / "rows.jsonl")
    raw = X.frozen_rows(source, "execution" if batch == "all" else "execution-sample")
    baseline = X.frozen_rows(M["G"]["PREVIOUS"], "execution")
    gold = R.read_jsonl(R.SOURCES["gold"])
    counts = Counter()
    detail = []
    for iid, row in rows.items():
        original = P.source_case(iid, index)
        case = {**original, "library": [*original["library"], *row["extra"]]}
        prior = {**original, "library": [*original["library"], *raw[iid]["extra"]]}
        bench = {**original, "library": [*original["library"], *baseline[iid]["extra"]]}
        truth = {tuple(key) for key in gold[iid]["targets"]}
        prior_hits = truth & P.visibility(prior, raw[iid]["tables"]["role"])
        old_hits = truth & P.visibility(bench, baseline[iid]["tables"]["new_evidence"])
        a = truth & P.visibility(case, row["tables"]["lexical"])
        b = truth & P.visibility(case, row["tables"]["role"])
        selected = {note["card"]: note for note in row["evidence"]
                    if "card" in note and note["card"] in row["tables"]["role"]}
        counts.update(tasks=1, gold=len(truth), prior_203=len(prior_hits), prior_200=len(old_hits),
                      lexical=len(a), role=len(b), role_added_vs_203=len(b - prior_hits),
                      role_removed_vs_203=len(prior_hits - b), role_added_vs_200=len(b - old_hits),
                      role_removed_vs_200=len(old_hits - b), role_added_vs_lexical=len(b - a),
                      role_removed_vs_lexical=len(a - b), role_cards=len(selected),
                      role_cross_file_cards=sum(note["outside_reference_file"] for note in selected.values()),
                      role_qualified_cards=sum("." in note["anchor"] for note in selected.values()),
                      checks=len(row["checks"]), valid_plans=bool(row["checks"]),
                      qualified_checks=sum("." in check["anchor"] for check in row["checks"]))
        detail.append({"iid": iid, "lexical": sorted(a), "role": sorted(b), "prior_203": sorted(prior_hits),
                       "prior_200": sorted(old_hits)})
    R.freeze_json(dest / "coverage.json", {"summary": dict(counts), "cases": detail})
    print(json.dumps(counts, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--batch", choices=("sample", "all"), default="sample")
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    replay(args.source, args.out, args.batch)
    score(args.source, args.out, args.batch)


if __name__ == "__main__":
    main()
