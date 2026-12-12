"""Audit both operation endpoints and their source relationship in frozen plans."""

from __future__ import annotations

import argparse
import ast
import gc
import json
import runpy
import sqlite3
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve()
EXACT_RUNNER = HERE.with_name("2026-12-07-s3-exact-operation-check.py")
OLD = runpy.run_path(str(EXACT_RUNNER))
E, X, P, F, R, S = (OLD[key] for key in ("E", "X", "P", "F", "R", "S"))
EV = E.EV
PLANS = R.RUNS / "200-s3-evidence-queries/20261207-executable-checks"
STRICT = R.RUNS / "202-s3-exact-operation-check/20261207-operation-replay"
EXP = "216-s3-plan-endpoint-audit"
SIDES = ("when", "effect")


def inputs():
    _, _, prompts = E.checked(PLANS)
    plans = X.frozen_rows(PLANS, "plan")
    records = R.read_jsonl(P.SOURCE / "rows.jsonl")
    strict = R.read_jsonl(STRICT / "rows.jsonl", "row_id")
    freeze = P.read_json(STRICT / "rows-freeze.json")
    assert freeze["rows_sha256"] == P.file_hash(STRICT / "rows.jsonl") and freeze["tasks"] == len(strict)
    # The 202 row IDs include the plan version.
    strict = {row["iid"]: row for row in strict.values() if row["plan_version"] == "200"}
    assert len(plans) == 299 and plans.keys() == records.keys() == prompts.keys() == strict.keys()
    return plans, records, prompts, strict


def input_hashes():
    files = {
        "runner": HERE,
        "syntax_matcher": EXACT_RUNNER,
        "relation_matcher": Path(EV.__file__),
        "wide_index": P.SOURCE / "rows.jsonl",
        "old_plan": PLANS / "plan.jsonl",
        "plan_prompt_metadata": PLANS / "inputs.jsonl",
        "old_strict": STRICT / "rows.jsonl",
        "old_coverage": STRICT / "coverage.json",
    }
    return {key: P.file_hash(path) for key, path in files.items()}


def location(node):
    return [node.lineno, node.col_offset, node.end_lineno, node.end_col_offset]


def operations(checks):
    result = []
    needed = defaultdict(set)
    for check in checks:
        patterns = {side: OLD["parse_operation"](check[side]) for side in SIDES}
        names = {side: ast.unparse(node) if node is not None else None for side, node in patterns.items()}
        for side, node in patterns.items():
            if node is not None:
                needed[type(node)].add(names[side])
        role = check["relation"]
        effect_pattern = patterns["effect"]
        receiver = effect_pattern.func if isinstance(effect_pattern, ast.Call) else effect_pattern
        target = ast.unparse(receiver) if receiver is not None and role in {"handoff", "any"} else None
        if target:
            needed[type(receiver)].add(target)
        result.append((patterns, names, target))
    return result, needed


def walk_occurrences(function, needed):
    observed = defaultdict(list)
    for stmt in function.body:
        for node in EV.lexical(stmt):
            kind = type(node)
            if kind not in needed:
                continue
            spelling = node.id if isinstance(node, ast.Name) else ast.unparse(node)
            if spelling in needed[kind]:
                observed[spelling].append(location(node))
    return {key: sorted({tuple(span) for span in spans}) for key, spans in observed.items()}


def matching_relationships(facts, check, patterns):
    relation = check["relation"]
    subject = check.get("subject", "")
    subject = subject if X.NAME.fullmatch(subject) else ""
    result = []
    for witness in facts:
        if relation != "any" and witness.kind != relation:
            continue
        names = witness.subjects | {name.rsplit(".", 1)[-1] for name in witness.subjects}
        if subject and subject not in names:
            continue
        if OLD["has_operation"](patterns["when"], witness.first) and OLD["has_operation"](
            patterns["effect"], witness.second, receiver=witness.kind == "handoff"
        ):
            result.append({"kind": witness.kind, "branch": witness.branch,
                           "when": location(witness.first), "effect": location(witness.second)})
    return result


def distinct_locations(left, right):
    return bool(left and right and (len(left) > 1 or len(right) > 1 or left[0] != right[0]))


def one(db, iid, case, checks, anchors, historical):
    statements, needed = operations(checks)
    canonical = case["library"][:len(case["bound"])]
    by_path = defaultdict(list)
    for card in canonical:
        by_path[card["key"][0]].append(card)
    scopes = [X.path_match(by_path, check["path"]) for check in checks]
    summaries = [{"when": [], "effect": [], "same_function": [], "relationships": []} for _ in checks]
    n_bound = 0
    sources = R.S163.sources_for(db, case["snapshot_id"], sorted(by_path)) if needed else {}
    for path, cards in sorted(by_path.items()):
        if not (source := sources.get(path)):
            continue
        definitions = R.definitions(source)
        for card in cards:
            if not card["source_lines"]:
                continue
            key = card["key"]
            lower, upper = min(card["source_lines"]), max(card["source_lines"])
            candidates = [fn for fn in definitions.get(key[1].replace(".<locals>.", "."), ())
                          if fn.lineno <= lower and upper <= fn.end_lineno]
            if len(candidates) != 1:
                continue
            n_bound += 1
            fn = candidates[0]
            occurrences = walk_occurrences(fn, needed)
            if not occurrences:
                continue
            facts = None
            for i, (patterns, text, receiver) in enumerate(statements):
                present = summaries[i]
                left = occurrences.get(text["when"], ())
                right = occurrences.get(text["effect"], ())
                for side, matches in zip(SIDES, (left, right)):
                    if matches:
                        present[side].append({"key": key, "n": len(matches), "first": matches[0]})
                if distinct_locations(left, right):
                    present["same_function"].append(key)
                if not (left and (right or (receiver and receiver in occurrences))):
                    continue
                if facts is None:
                    facts = EV.collect(fn)
                support = matching_relationships(facts, checks[i], patterns)
                if support:
                    present["relationships"].append({"key": key, "n": len(support), "first": support[0]})
    items = []
    assert len(checks) == len(historical["evidence"])
    for n, check in enumerate(checks):
        paths = scopes[n]
        matched = summaries[n]
        items.append({
            "plan_no": n + 1,
            "basis": check["basis"], "line": check["line"],
            "legal_basis": check["basis"] in anchors,
            "positive_line": check["line"] > 0,
            "anchored": check["line"] in anchors.get(check["basis"], ()),
            "path_hint": check["path"], "scope": sorted(paths),
            "declared_relation": check["relation"],
            "operations": {side: check[side] for side in SIDES},
            "parsed": {side: statements[n][1][side] is not None for side in SIDES},
            **matched,
            "202_confirmed": historical["evidence"][n]["confirmed"],
            "202_promoted": bool(historical["evidence"][n]["promoted"]),
        })
    return {"iid": iid, "n_indexed": len(canonical), "n_bound": n_bound, "files": len(sources), "checks": items}


def self_check():
    sample = ast.parse("def f(x):\n    if x is None:\n        return normalize(x)\n").body[0]
    plan = {"when": "x is None", "effect": "normalize(x)", "relation": "guard", "subject": "x"}
    clauses, needed = operations([plan])
    actual = walk_occurrences(sample, needed)
    assert distinct_locations(actual["x is None"], actual["normalize(x)"])
    assert len(matching_relationships(EV.collect(sample), plan, clauses[0][0])) == 1
    assert not matching_relationships(EV.collect(sample), {**plan, "relation": "flow"}, clauses[0][0])
    assert not distinct_locations([(1, 0, 1, 4)], [(1, 0, 1, 4)])


def prepare(out, probes):
    plans, records, prompts, strict = inputs()
    self_check()
    ids = sorted(probes or plans)
    if not probes:
        R.freeze_json(out / "manifest.json", {"experiment": EXP, "ids": ids, "sha256": input_hashes(),
                      "gold_reads": 0, "model_requests": 0, "issue_executions": 0})
    path = out / "rows.jsonl" if out else None
    done = R.read_jsonl(path) if not probes else {}
    assert done.keys() <= set(ids)
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db, warnings.catch_warnings():
        db.execute("PRAGMA query_only=ON")
        warnings.simplefilter("ignore", SyntaxWarning)
        for n, iid in enumerate((key for key in ids if key not in done), len(done) + 1):
            packet = F.read_case(PLANS, iid, prompts)
            case = P.source_case(iid, records)
            assert R.digest(packet["prompt"]) == prompts[iid]["prompt_sha256"]
            row = one(db, iid, case, plans[iid]["checks"], packet["anchors"], strict[iid])
            if probes:
                print(iid, row["n_bound"], [(item["parsed"], bool(item["when"]), bool(item["effect"]),
                                             bool(item["relationships"])) for item in row["checks"]], flush=True)
            else:
                S.append(path, row)
            del case, packet, row
            gc.collect()
            if n % 12 == 0 or n == len(ids):
                rss = F.memguard.check(X.RAM_MIB, iid)
                print(f"endpoints {n}/{len(ids)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    if not probes:
        assert R.read_jsonl(path).keys() == plans.keys()
        R.freeze_json(out / "rows-freeze.json", {"rows_sha256": P.file_hash(path), "tasks": len(ids)})


def summarize(out):
    manifest = P.read_json(out / "manifest.json")
    rows = X.frozen_rows(out, "rows")
    assert manifest["sha256"] == input_hashes() and rows.keys() == set(manifest["ids"])
    counts = Counter()
    by_region = {"wide": Counter(), "declared": Counter()}
    for row in rows.values():
        counts.update(tasks=1, indexed=row["n_indexed"], bound=row["n_bound"], files=row["files"])
        task_found = dict.fromkeys(by_region, False)
        for item in row["checks"]:
            counts.update(
                checks=1, legal_basis=item["legal_basis"], positive_line=item["positive_line"],
                both_reference_fields=item["legal_basis"] and item["positive_line"], anchored=item["anchored"],
                parsed_when=item["parsed"]["when"], parsed_effect=item["parsed"]["effect"],
                parsed_both=all(item["parsed"].values()),
                named_scope=bool(item["scope"]), legacy_relation=item["202_confirmed"] > 0,
                legacy_promoted=item["202_promoted"],
            )
            for region, totals in by_region.items():
                scope = set(item["scope"]) if region == "declared" else set()
                permitted = lambda key: not scope or key[0] in scope
                left = [hit for hit in item["when"] if permitted(hit["key"])]
                right = [hit for hit in item["effect"] if permitted(hit["key"])]
                same = [key for key in item["same_function"] if permitted(key)]
                proof = [hit for hit in item["relationships"] if permitted(hit["key"])]
                single = all(sum(hit["n"] for hit in side) == 1 for side in (left, right))
                repeated = single and left[0]["key"] == right[0]["key"] and left[0]["first"] == right[0]["first"]
                totals.update(
                    when=bool(left), effect=bool(right), both=bool(left and right),
                    both_unique_and_distinct=single and not repeated, same_function=bool(same),
                    proven_relation=bool(proof),
                    typed_proven_relation=bool(proof) and item["declared_relation"] != "any",
                )
                task_found[region] |= bool(proof)
        for region, flag in task_found.items():
            by_region[region]["tasks_with_relation"] += flag
    assert (counts["tasks"], counts["checks"], counts["both_reference_fields"]) == (299, 897, 0)
    report = {"counts": dict(counts), "by_region": {scope: dict(value) for scope, value in by_region.items()},
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "gold_reads": 0,
              "model_requests": 0, "issue_executions": 0}
    R.freeze_json(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "summary"))
    cli.add_argument("--out", type=Path)
    cli.add_argument("--probe", nargs="*", default=[])
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    if args.stage == "prepare":
        assert args.out or args.probe
        prepare(args.out, args.probe)
    else:
        assert args.out and not args.probe
        summarize(args.out)


if __name__ == "__main__":
    main()
