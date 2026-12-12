"""Replay planned source relationships within and beyond their original paths."""

from __future__ import annotations

import argparse
import ast
import gc
import json
import runpy
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve()
PRIOR_RUNNER = HERE.with_name("2026-12-08-s3-issue-fact-terminal.py")
BASE = runpy.run_path(str(PRIOR_RUNNER))
P, F, R, S, X, T, M = (BASE[key] for key in ("P", "F", "R", "S", "X", "T", "M"))
PREVIOUS = R.RUNS / "214-s3-issue-fact-priority/20261208-frozen-exchange"
EXP = "215-s3-source-relation-scope"
REVIEW = BASE["REPLAY"]["OLD"]
ADMISSION = REVIEW["ADMISSION"]
E200 = M["OLD"]["E200"]
EV = E200["EV"]
ARMS = ("A", "B")


def references():
    rows, previous, records, interface, plans, _ = BASE["inputs"](PREVIOUS)
    terminal = BASE["checked"](PREVIOUS)["items"]
    assert rows.keys() == records.keys() == plans.keys() == terminal.keys()
    return rows, previous, records, interface, plans, terminal


def hashes():
    files = {
        "runner": HERE,
        "reference_runner": PRIOR_RUNNER,
        "reference_rows": PREVIOUS / "rows.jsonl",
        "reference_inputs": PREVIOUS / "terminal/input-freeze.json",
        "reference_scores": PREVIOUS / "terminal/scored.jsonl",
        "model_plans": BASE["H"]["PRIOR"] / "plan.jsonl",
        "source_index": P.SOURCE / "rows.jsonl",
        "source_relations": Path(EV.__file__),
        "interface": T.INTERFACE,
    }
    return {key: P.file_hash(path) for key, path in files.items()}


def checks_with_scope(plans, search):
    result = []
    for n, check in enumerate(plans):
        kind = check["relation"]
        scope = X.path_match(search.paths, check["path"])
        trigger = set(X.TOKENIZE(check["when"]))
        effect = set(X.TOKENIZE(check["effect"]))
        left, right = trigger - effect, effect - trigger
        if kind not in E200["KINDS"] or not (scope and left and right):
            continue
        name = X.NAME.search(check["symbol"])
        subject = check.get("subject", "")
        result.append({
            "plan": n, "scope": sorted(scope), "kind": kind, "when": sorted(left), "effect": sorted(right),
            "symbol": name[0].casefold() if name else "",
            "subject": subject if X.NAME.fullmatch(subject) else "",
        })
    return result


def matches(fact, kind, when, effect, subject):
    witness, left, right, names = fact
    if witness.kind != kind or (subject and subject not in names):
        return None
    first, second = left & when, right & effect
    if not first or not second:
        return None
    return first, second


def witness_lines(witness):
    if witness.kind == "guard":
        return set(range(min(witness.first.lineno, witness.second.lineno), witness.second.end_lineno + 1))
    return set(range(witness.first.lineno, witness.first.end_lineno + 1)) | set(
        range(witness.second.lineno, witness.second.end_lineno + 1)
    )


def inspect(index, checks, width_order, visible):
    local, outside, inspections = [], [], []
    for check in checks:
        scoped = set(check["scope"])
        when, effect = set(check["when"]), set(check["effect"])
        subject, kind, symbol = (check[name] for name in ("subject", "kind", "symbol"))
        groups = [], []
        represented = []
        for key, facts in index.facts.items():
            path, name = key
            lines = index.contents[path]
            short_name = name.casefold()
            exact = bool(symbol and (short_name == symbol or short_name.endswith("." + symbol)))
            best = None
            for record in facts:
                hit = matches(record, kind, when, effect, subject)
                if hit is None:
                    continue
                first, second = hit
                witness = record[0]
                needed = tuple(sorted(n for n in witness_lines(witness) if lines[n - 1].strip()))
                if key in visible:
                    if set(needed) <= visible[key]:
                        represented.append({"key": list(key), "lines": list(needed)})
                        break
                    continue
                rank = (-exact, -min(len(first), len(second)), -len(first | second), len(needed),
                        width_order[key], needed)
                if best is None or rank < best[0]:
                    best = (rank, {"key": list(key), "plan": check["plan"], "kind": kind,
                                   "branch": witness.branch, "lines": list(needed),
                                   "when": sorted(first), "effect": sorted(second)})
            if best is not None:
                groups[path not in scoped].append(best)
        within, beyond = ([row for _, row in sorted(group, key=lambda item: item[0])] for group in groups)
        inspections.append({**check, "present": represented, "within": [row["key"] for row in within],
                            "beyond": [row["key"] for row in beyond]})
        if not represented:
            local.extend(within)
            outside.extend(beyond)
    return local, outside, inspections


def build_exchange(iid, case, original, proposals, index, slots, units, before, search, plans, meter, interface, cap):
    library = case["library"]
    prior_length = len(library)
    requirements = ADMISSION["scope_requirements"](search, plans)
    issue_words = REVIEW["matching_words"](R.read_packet("local", iid)["issue"])
    seen = set().union(*(units[idx] for idx in original))
    counts = Counter()
    for proposal in proposals:
        key = tuple(proposal["key"])
        source = index.contents[key[0]]
        body = "\n".join(f"{n}: {source[n - 1]}" for n in proposal["lines"])
        card = {"key": list(key), "id": index.cards[key]["id"], "source_lines": proposal["lines"],
                "text": f"{index.cards[key]['id']} {key[0]}::{key[1]}\n{body}\n\n"}
        assert F.block_rows(card) == [[n, source[n - 1]] for n in proposal["lines"]]
        library.append(card)
        tags = REVIEW["tags"](card, issue_words, requirements)
        values = ADMISSION["plan_evidence"](library, [*original, prior_length], search, requirements)
        new = {prior_length: tags - seen}
        table, swap, attempts = REVIEW["replace"](
            iid, case, original, [prior_length], slots, before, values, units, new, meter, interface, cap
        )
        counts.update(attempts)
        library.pop()
        if swap:
            prompt, allowed = T.render(iid, {**case, "library": [*library, card]}, table, interface)
            estimate = meter.prompt(prompt)
            assert len(table) == len(allowed) == len(original) and estimate <= cap
            return {"table": table, "move": swap, "witness": proposal,
                    "sha256": R.digest(prompt), "estimate": estimate}, card, counts
    return None, None, counts


def one(db, iid, case, baseline, previous, plans, interface, meter, limit):
    library = case["library"]
    search = X.Search(case)
    width_order = {tuple(card["key"]): i for i, card in enumerate(library[:len(case["bound"])])}
    library.extend(previous["extra"])
    original = baseline["table"]
    base_text, base_keys = T.render(iid, case, original, interface)
    assert R.digest(base_text) == limit["sha256"] and len(base_keys) == limit["width"]
    unchanged = {k: baseline[k] for k in ("table", "sha256", "estimate")} | {"move": None, "witness": None}
    result = {"iid": iid, "original": original, "checks": [], "definitions": 0, "files": 0,
              "arms": {"A": unchanged, "B": unchanged}, "extra": [], "attempts": {}}
    checks = checks_with_scope(plans, search)
    if not checks:
        return result
    contents = R.S163.sources_for(db, case["snapshot_id"], sorted(search.paths))
    index = EV.SourceEvidence(case, contents, R.definitions, X.TOKENIZE)
    visible = {tuple(library[i]["key"]): set(library[i]["source_lines"]) for i in original}
    local, outside, inspections = inspect(index, checks, width_order, visible)
    result.update(checks=inspections, definitions=len(index.cards), files=len(contents))

    requirements = ADMISSION["scope_requirements"](search, plans)
    issue_words = REVIEW["matching_words"](R.read_packet("local", iid)["issue"])
    units = {i: REVIEW["tags"](library[i], issue_words, requirements) for i in original}
    present = Counter(unit for i in original for unit in units[i])
    supplementary, core = REVIEW["available_slots"](case, original, previous, units, present, width_order)
    pinned = baseline["move"]["new"] if baseline["move"] else None
    slots = [slot for slot in supplementary + core if original[slot] != pinned]
    if not slots:
        return result
    evidence = ADMISSION["plan_evidence"](library, original, search, requirements)
    before = ADMISSION["best_evidence"](original, evidence)
    selected = None
    for arm, offers in (("A", local), ("B", outside)):
        selected, card, attempts = build_exchange(
            iid, case, original, offers, index, slots, units, before, search, plans, meter, interface, limit["estimate"]
        )
        result["attempts"][arm] = dict(attempts)
        if selected is not None:
            result["extra"] = [card]
            result["arms"][arm] = selected
            result["arms"]["B"] = selected
            break
    return result


def self_check():
    source = "def example(value):\n    if value is None:\n        return normalize(value)\n"
    fn = ast.parse(source).body[0]
    parsed = []
    for item in EV.collect(fn):
        parsed.append((item, set(X.TOKENIZE(ast.unparse(item.first))),
                       set(X.TOKENIZE(ast.unparse(item.second))), item.subjects))
    guard = [item for item in parsed if matches(item, "guard", {"value"}, {"normalize"}, "value")]
    assert len(guard) == 1 and witness_lines(guard[0][0]) == {2, 3}
    assert not matches(guard[0], "flow", {"value"}, {"normalize"}, "value")
    assert not matches(guard[0], "guard", {"value"}, {"normalize"}, "unbound")
    return 3


def prepare(out, samples):
    old, prior, records, interface, plans, terminal = references()
    count = self_check()
    ids = sorted(samples or records)
    if not samples:
        R.freeze_json(out / "manifest.json", {"experiment": EXP, "sha256": hashes(), "ids": ids,
                      "max_exchanges": 1, "model_requests": 0, "issue_executions": 0, "self_checks": count})
    path = out / "rows.jsonl" if out else None
    saved = R.read_jsonl(path) if not samples else {}
    assert saved.keys() <= set(ids)
    start = time.monotonic()
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((key for key in ids if key not in saved), len(saved) + 1):
            case = P.source_case(iid, records)
            row = one(db, iid, case, old[iid]["arms"]["D"], prior[iid], plans[iid]["checks"],
                      interface, meter, terminal[iid])
            if samples:
                print(iid, len(row["checks"]), row["definitions"], row["files"], row["attempts"],
                      {arm: bool(value["move"]) for arm, value in row["arms"].items()}, flush=True)
            else:
                S.append(path, row)
            del row, case
            gc.collect()
            M["announce"]("source check", n, len(ids), start, iid)
    if not samples:
        assert R.read_jsonl(path).keys() == records.keys()
        R.freeze_json(out / "rows-freeze.json", {"rows_sha256": P.file_hash(path), "tasks": len(ids)})


def checked(out):
    manifest = P.read_json(out / "manifest.json")
    assert manifest["experiment"] == EXP and manifest["sha256"] == hashes()
    rows = X.frozen_rows(out, "rows")
    assert len(rows) == 299 and rows.keys() == set(manifest["ids"])
    return rows


def score(out):
    rows = checked(out)
    old, prior, records, interface, _, terminal = references()
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert rows.keys() == old.keys() == gold.keys()
    totals = Counter()
    path = out / "scored.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= rows.keys()
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    for iid, row in sorted(rows.items()):
        case = P.source_case(iid, records)
        case["library"].extend([*prior[iid]["extra"], *row["extra"]])
        original = row["original"]
        assert original == old[iid]["arms"]["D"]["table"]
        target = set(map(tuple, gold[iid]["targets"]))
        covered = P.visibility(case, original) & target
        by_scope = {area: {tuple(key) for check in row["checks"] if not check["present"] for key in check[area]}
                    for area in ("within", "beyond")}
        eligible = {area: sorted(found & (target - covered)) for area, found in by_scope.items()}
        totals.update(tasks=1, gold=len(target), reference=len(covered), files=row["files"],
                      valid_checks=len(row["checks"]), with_checks=bool(row["checks"]),
                      covered_checks=sum(bool(check["present"]) for check in row["checks"]),
                      within_targets=len(eligible["within"]), beyond_targets=len(eligible["beyond"]),
                      only_beyond_targets=len(set(eligible["beyond"]) - set(eligible["within"])))
        hits = {}
        for arm, value in row["arms"].items():
            table = value["table"]
            prompt, allowed = T.render(iid, case, table, interface)
            assert len(table) == len(allowed) == terminal[iid]["width"]
            assert sum(a != b for a, b in zip(table, original)) <= 1
            assert value["estimate"] == meter.prompt(prompt) <= terminal[iid]["estimate"]
            assert R.digest(prompt) == value["sha256"]
            hits[arm] = P.visibility(case, table) & target
            totals.update({arm + "_coverage": len(hits[arm]), arm + "_changed": value["move"] is not None,
                           arm + "_added": len(hits[arm] - covered), arm + "_lost": len(covered - hits[arm])})
        totals.update(B_vs_A_added=len(hits["B"] - hits["A"]), B_vs_A_lost=len(hits["A"] - hits["B"]))
        detail = {"iid": iid, "reference": sorted(covered), "eligible": eligible,
                  "hits": {arm: sorted(observed) for arm, observed in hits.items()}}
        if iid in done:
            assert json.loads(json.dumps(detail)) == done[iid]
        else:
            S.append(path, detail)
        del case
    assert (totals["tasks"], totals["gold"], totals["reference"]) == (299, 321, 236)
    report = {"counts": dict(totals), "terminal": totals["B_added"] > 0,
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "scores_sha256": P.file_hash(path),
              "model_requests": 0, "issue_executions": 0}
    R.freeze_json(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--probe", nargs="*", default=[])
    args = parser.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    if args.stage == "prepare":
        assert args.out or args.probe
        prepare(args.out, args.probe)
    else:
        assert args.out and not args.probe
        score(args.out)


if __name__ == "__main__":
    main()
