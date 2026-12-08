"""Replay two assertion-based admission policies with the frozen 208 budget."""

from __future__ import annotations

import argparse
import ast
import gc
import json
import keyword
import re
import runpy
import sqlite3
import statistics
import time
from collections import Counter
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve()
FLOW_FILE = HERE.with_name("2026-12-08-s3-assertion-value-flow.py")
FULL_FILE = HERE.with_name("2026-12-08-s3-boundary-admission-full.py")
FLOW = runpy.run_path(str(FLOW_FILE))
FULL = runpy.run_path(str(FULL_FILE))
M, P, F, R, S, X, H, T, REFERENCE = (FULL[key] for key in ("M", "P", "F", "R", "S", "X", "H", "T", "REFERENCE"))
LOOKUP = M["LOOKUP"]
BASE = M["OLD"]["A206"]
EXP = "212-s3-assertion-provenance"
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
OMIT = frozenset(keyword.kwlist) | frozenset("""
    none false true assert assertequal pytest self expected actual result results test tests testing
    means module function needs python return adding class method public calling called arguments argument
    example because should would could value values when with from given following error issue problem
    using other about have here there where only need must type same used code this that these those
    first second current before after instead then line lines does this show know something object
    gets gives make which them they string data main input output name file files numpy django sympy
    astropy pylint xarray sklearn matplotlib sphinx
""".split())
ARMS = ("A", "B")
HOPS = 2
CANDIDATE_ASSERTIONS = 12
SOURCE_BATCH = 48
IMPORT_LIMIT = 32


class SourceFiles(Mapping):
    def __init__(self, db, snapshot, paths):
        self.db, self.snapshot, self.paths = db, snapshot, set(paths)

    def __iter__(self):
        return iter(sorted(self.paths))

    def __len__(self):
        return len(self.paths)

    def __contains__(self, path):
        return path in self.paths

    def __getitem__(self, path):
        if path not in self.paths:
            raise KeyError(path)
        return R.S163.sources_for(self.db, self.snapshot, [path]).get(path) or ""


class AssertionSourceIndex(LOOKUP.SourceIndex):
    def __init__(self, sources):
        super().__init__(sources, {})
        self.public_bindings = {}

    def public(self, name, seen=()):
        if len(seen) >= IMPORT_LIMIT:
            self.import_recursion_errors += 1
            return None
        if seen:
            return super().public(name, seen)
        if name not in self.public_bindings:
            self.public_bindings[name] = super().public(name)
        return self.public_bindings[name]


def words(text):
    return {word.lower() for word in WORD.findall(text) if len(word) >= 3} - OMIT


def cues(issue, checks):
    observed = words(issue)
    planned = words(" ".join(check[k] for check in checks for k in ("when", "effect", "subject", "symbol")))
    names = words(" ".join(check["symbol"] for check in checks))
    terms = sorted(observed | planned)
    expression = re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", re.I) if terms else None
    return observed, planned, names, expression


def tests(tree):
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef) and stmt.name.startswith("test"):
            yield stmt, ""
        elif isinstance(stmt, ast.ClassDef):
            for method in stmt.body:
                if isinstance(method, ast.FunctionDef) and method.name.startswith("test"):
                    args = method.args.posonlyargs + method.args.args
                    yield method, args[0].arg if args else ""


def point(path, lines, node):
    return {"path": path, "line": node.lineno, "end": node.end_lineno,
            "source": "\n".join(lines[node.lineno - 1:node.end_lineno])}


def candidate_fragment(index, entity):
    path, fn = entity
    statements = LOOKUP.S147.lexical
    returns = FLOW["return_sites"](fn, statements)
    finish = returns[-1] if returns else None
    body = fn.body[0]
    signature = list(range(fn.lineno, min(body.lineno - 1, fn.lineno + 7) + 1)) or [fn.lineno]
    if finish is None:
        snippet = list(range(body.lineno, min(body.lineno + 2, fn.end_lineno) + 1))
    else:
        writes = LOOKUP.S147.bindings(fn.body)
        origin = FLOW["find_call"](finish.value, finish, FLOW["simple_definitions"](fn, writes), fn.body, statements)
        selected = (*origin.definitions, finish) if origin else (finish,)
        snippet = [n for stmt in selected for n in range(stmt.lineno, min(stmt.end_lineno, stmt.lineno + 5) + 1)]
    return sorted({n for n in signature + snippet if index.lines[path][n - 1].strip()})


def test_assertions(index, path, source, issue_words, plan_words, plan_names, counts):
    tree = LOOKUP.S169.parse(source)
    if tree is None:
        counts["syntax_unknown"] += 1
        return
    counts["parsed_tests"] += 1
    lines = source.splitlines()
    nodes = LOOKUP.S147.lexical
    globals_ = LOOKUP.S147.bindings(tree.body)
    for fn, receiver in tests(tree):
        writes = LOOKUP.S147.bindings(fn.body)
        definitions = FLOW["simple_definitions"](fn, writes)
        for stmt in fn.body:
            operands = FLOW["observed"](stmt, receiver)
            if not operands:
                continue
            counts["assertions_seen"] += 1
            assertion = point(path, lines, stmt)
            if len(assertion["source"]) > 2500:
                counts["long_assertion"] += 1
                continue
            for n, operand in enumerate(operands):
                origin = FLOW["find_call"](operand, stmt, definitions, fn.body, nodes)
                if origin is None:
                    continue
                called = point(path, lines, origin.call)
                related = words(called["source"] + " " + assertion["source"])
                common = sorted(related & (issue_words | plan_words))
                call_name = FLOW["name_of"](origin.call.func).rsplit(".", 1)[-1].lower()
                if not common or (len(common) < 2 and call_name not in common):
                    continue
                counts["matching_operands"] += 1
                entry, receiver_nodes = FLOW["test_target"](index, path, fn, origin.call, writes, tree, globals_, LOOKUP)
                if entry is None or not isinstance(entry[1], ast.FunctionDef):
                    counts["unknown_entry"] += 1
                    continue
                head = index.names[entry]
                target, trail = FLOW["follow_returns"](index, entry, origin.projection, LOOKUP, HOPS)
                tail = index.names[target]
                counts["bound_operand"] += 1
                counts["distinct_source_operands"] += tail != head
                exact = head[1].rsplit(".", 1)[-1].lower() in plan_names or call_name in plan_names
                rank = (-int(exact), -len(set(common) & issue_words), -len(set(common) & plan_words),
                        n, path, stmt.lineno, origin.call.lineno)
                yield rank, {"assertion": assertion, "operand": n + 1, "test_call": called,
                             "test_definitions": [point(path, lines, st) for st in (*receiver_nodes, *origin.definitions)],
                             "projection": origin.projection, "entry": head, "producer": tail, "trace": trail,
                             "matches": common, "entry_lines": candidate_fragment(index, entry),
                             "producer_lines": candidate_fragment(index, target)}


def assertions(db, snapshot, issue, checks):
    listed = [path for path, in db.execute("SELECT path FROM snapshot_file_memberships WHERE snapshot_id=?", (snapshot,))
              if path.endswith(".py")]
    test_paths = sorted(path for path in listed if S.P0._is_test_path(path))
    implementations = set(listed).difference(test_paths)
    issue_words, plan_words, plan_names, matcher = cues(issue, checks)
    index = AssertionSourceIndex(SourceFiles(db, snapshot, implementations))
    counts = Counter(test_files=len(test_paths))
    sources = {}
    if matcher is None:
        return [], counts, index
    for start in range(0, len(test_paths), SOURCE_BATCH):
        raw = R.S163.sources_for(db, snapshot, test_paths[start:start + SOURCE_BATCH])
        for path, text in sorted(raw.items()):
            if not text or "assert" not in text or not matcher.search(text):
                continue
            counts["tested_files"] += 1
            for rank, item in test_assertions(index, path, text, issue_words, plan_words, plan_names, counts):
                key = item["entry"], item["producer"]
                if key not in sources or rank < sources[key][0]:
                    sources[key] = rank, item
    counts["import_recursion_unknown"] = index.import_recursion_errors
    ordered = [item for _, item in sorted(sources.values(), key=lambda pair: (pair[1]["entry"] == pair[1]["producer"], pair[0]))]
    return ordered, counts, index


def reserved_table(iid, case, original, prior, checks, witnesses, index, interface, meter, estimate):
    choices = {arm: list(original) for arm in ARMS}
    library = case["library"]
    active = P.visibility(case, original)
    search = X.Search(case)
    requirements = BASE["scope_requirements"](search, checks)
    values = BASE["plan_evidence"](library, original, search, requirements)
    protected = {i for note in prior["evidence"]["new_evidence"] for i in note["promoted"]}
    best = BASE["best_evidence"](original, values)
    counts = Counter()
    for order, evidence in enumerate(witnesses[:CANDIDATE_ASSERTIONS], 1):
        targets = {"A": evidence["entry"], "B": evidence["producer"]}
        line_lists = {"A": evidence["entry_lines"], "B": evidence["producer_lines"]}
        if set(targets.values()) <= active:
            counts["already_present"] += 1
            continue
        size = len(library)
        cards = {}
        for arm in ARMS:
            if targets[arm] not in active:
                card = M["add_excerpt"](case, targets[arm], line_lists[arm], index.lines)
                if card is not None:
                    cards[arm] = card
        eligible_arms = {arm for arm in ARMS if targets[arm] not in active}
        if cards.keys() != eligible_arms:
            counts["source_unavailable"] += 1
            del library[size:]
            continue
        values.update(BASE["plan_evidence"](library, cards.values(), search, requirements))
        for slot in reversed(range(len(case["fallback"]), len(original))):
            if original[slot] in protected or tuple(library[original[slot]]["key"]) in targets.values():
                continue
            proposals = {arm: list(original) for arm in ARMS}
            for arm, card in cards.items():
                proposals[arm][slot] = card
            if any(any(new < old for new, old in zip(BASE["best_evidence"](table, values), best))
                   for table in proposals.values()):
                counts["preserve_evidence"] += 1
                continue
            if all(meter.prompt(T.render(iid, case, table, interface)[0]) <= estimate for table in proposals.values()):
                return proposals, {"witness": order, "slot": slot + 1, "used": evidence}, counts
            counts["token_cap"] += 1
        counts["no_common_slot"] += 1
        del library[size:]
    return choices, None, counts


def one(db, iid, case, local, original, prior, checks, interface, meter, expected):
    assert case["snapshot_id"] == local["snapshot_id"]
    case["library"].extend(prior["extra"])
    base, ref = T.render(iid, case, original, interface)
    assert R.digest(base) == expected["sha256"]
    assert len(ref) == len(original) == expected["width"]
    limit = meter.prompt(base)
    assert limit == expected["estimate"]
    witnesses, counts, index = assertions(db, case["snapshot_id"], local["issue"], checks)
    reached = {"A": sorted({item["entry"] for item in witnesses}), "B": sorted({item["producer"] for item in witnesses}),
               "intermediate": sorted({tuple(step["callee"]) for item in witnesses for step in item["trace"]})}
    tables, change, skipped = reserved_table(iid, case, original, prior, checks, witnesses, index, interface, meter, limit)
    core = case["fallback"]
    original_keys = set(map(tuple, ref.values()))
    arms = {}
    for arm, table in tables.items():
        prompt, keys = T.render(iid, case, table, interface)
        tokens = meter.prompt(prompt)
        assert table[:len(core)] == core and len(keys) == len(ref) and tokens <= limit
        assert len(set(map(tuple, keys.values())) - original_keys) <= 1
        arms[arm] = {"keys": list(keys.values()), "estimate": tokens, "sha256": R.digest(prompt)}
    return {"iid": iid, "counts": dict(counts), "witnesses": len(witnesses), "reached": reached,
            "menu": witnesses[:CANDIDATE_ASSERTIONS], "reference": {"keys": list(ref.values()), "estimate": limit},
            "change": change, "skipped": dict(skipped), "arms": arms}


def inputs():
    ref, prior, records, interface = H["materials"](REFERENCE)
    plans = X.frozen_rows(H["PRIOR"], "plan")
    terminal = H["checked"](REFERENCE, REFERENCE / "terminal")["inputs"]
    assert records.keys() == ref.keys() == prior.keys() == plans.keys() == terminal.keys() and len(plans) == 299
    return ref, prior, records, interface, plans, terminal


def hashes():
    files = {"runner": HERE, "flow": FLOW_FILE, "reference_loader": FULL_FILE,
             "source": P.SOURCE / "rows.jsonl", "reference": REFERENCE / "rows.jsonl",
             "reference_terminal": REFERENCE / "terminal/input-freeze.json", "plan": H["PRIOR"] / "plan.jsonl",
             "execution": H["PRIOR"] / "execution.jsonl", "interface": T.INTERFACE}
    return {name: P.file_hash(file) for name, file in files.items()}


def prepare(out, only=()):
    ref, prior, records, interface, plans, terminal = inputs()
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    selected = sorted(only or records)
    assert set(selected) <= records.keys()
    manifest = {"experiment": EXP, "sha256": hashes(), "ids": selected, "hops": HOPS, "menu_cap": CANDIDATE_ASSERTIONS,
                "import_limit": IMPORT_LIMIT,
                "model_requests": 0, "issue_executions": 0, "test_executions": 0, "self_checks": FLOW["self_check"](LOOKUP)}
    if not only:
        R.freeze_json(out / "manifest.json", manifest)
    path = out / "rows.jsonl" if out is not None else None
    done = R.read_jsonl(path) if not only else {}
    assert done.keys() <= set(selected)
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((i for i in selected if i not in done), len(done) + 1):
            case = P.source_case(iid, records)
            result = one(db, iid, case, R.read_packet("local", iid), ref[iid]["tables"]["no_conflict"], prior[iid],
                         plans[iid]["checks"], interface, meter, terminal[iid])
            if only:
                print(json.dumps({key: result[key] for key in ("iid", "counts", "witnesses", "skipped")}
                                 | {"change": result["change"] is not None}, ensure_ascii=False), flush=True)
            else:
                S.append(path, result)
            del case, result
            gc.collect()
            M["announce"]("assertions", n, len(selected), start, iid)
    if not only:
        assert R.read_jsonl(path).keys() == set(manifest["ids"])
        R.freeze_json(out / "rows-freeze.json", {"rows_sha256": P.file_hash(path), "tasks": len(selected)})


def score(out):
    manifest = P.read_json(out / "manifest.json")
    assert manifest["sha256"] == hashes()
    rows = X.frozen_rows(out, "rows")
    assert rows.keys() == set(manifest["ids"]) and len(rows) == 299
    truth = R.read_jsonl(R.SOURCES["gold"])
    assert truth.keys() == rows.keys()
    path = out / "scored.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= rows.keys()
    totals, meta = Counter(), Counter()
    status = Counter()
    for iid, row in rows.items():
        gold = set(map(tuple, truth[iid]["targets"]))
        reference = set(map(tuple, row["reference"]["keys"]))
        expected = gold & reference
        omitted = gold - reference
        hits = {arm: gold & set(map(tuple, row["arms"][arm]["keys"])) for arm in ARMS}
        reached = {arm: omitted & set(map(tuple, row["reached"][arm])) for arm in (*ARMS, "intermediate")}
        totals.update(tasks=1, gold=len(gold), ref=len(expected), missed=len(omitted), anchors=bool(row["witnesses"]),
                      verified=bool(row["reached"]["intermediate"]), replaced=row["change"] is not None,
                      changed_A_B=row["arms"]["A"]["keys"] != row["arms"]["B"]["keys"])
        for arm in ARMS:
            hit = hits[arm]
            totals.update({arm + "_coverage": len(hit), arm + "_vs_208_added": len(hit - expected),
                           arm + "_vs_208_removed": len(expected - hit), arm + "_reached": len(reached[arm])})
        totals.update(B_vs_A_added=len(hits["B"] - hits["A"]), B_vs_A_removed=len(hits["A"] - hits["B"]),
                      new_reach_B_vs_A=len(reached["B"] - reached["A"]),
                      intermediate_reach=len(reached["intermediate"]))
        meta.update(row["counts"])
        status.update(row["skipped"])
        result = {"iid": iid, "gold": len(gold), "ref": sorted(expected), "covered": {a: sorted(v) for a, v in hits.items()},
                  "reached": {a: sorted(v) for a, v in reached.items()}, "A_to_B": len(hits["B"]) - len(hits["A"])}
        if iid in done:
            assert json.loads(json.dumps(result)) == done[iid]
        else:
            S.append(path, result)
    assert (totals["gold"], totals["ref"], totals["missed"]) == (321, 235, 86)
    report = {"counts": dict(totals), "steps": dict(meta), "placement_checks": dict(status),
              "median_bound_anchors": statistics.median(row["witnesses"] for row in rows.values()),
              "estimate_sums": {arm: sum(row["arms"][arm]["estimate"] for row in rows.values()) for arm in ARMS},
              "numeric_gate": all(totals["B_coverage"] > totals[key] for key in ("ref", "A_coverage")),
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "score_sha256": P.file_hash(path),
              "model_requests": 0, "issue_executions": 0, "test_executions": 0}
    R.freeze_json(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "score", "self-check"))
    cli.add_argument("--out", type=Path)
    cli.add_argument("--probe", nargs="*", default=[])
    args = cli.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    if args.stage == "self-check":
        print(FLOW["self_check"](LOOKUP), flush=True)
    elif args.stage == "prepare":
        assert args.out or args.probe
        prepare(args.out, args.probe)
    else:
        assert args.out and not args.probe
        score(args.out)


if __name__ == "__main__":
    main()
