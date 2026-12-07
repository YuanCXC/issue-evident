"""Admit source-bound report clues from the indexed and consulted definitions."""
from __future__ import annotations

import argparse
import ast
import doctest
import json
import re
import sqlite3
import textwrap
import time
from collections import Counter
from contextlib import closing
from pathlib import Path, PurePosixPath
import runpy


A = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-plan-preserving-admission.py")))
X, P, F, R, S, PRIOR = (A[name] for name in ("X", "P", "F", "R", "S", "PRIOR"))
EV = A["W"]["E"]["EV"]
EXP = "207-s3-source-bound-admission"
FRAME = re.compile(r"^\s*File [\"']([^\"']+)[\"'], line (\d+), in ([A-Za-z_]\w*)\b", re.M)
FENCE = re.compile(r"^[ \t]*```(?:python\d*|py)?[ \t]*\n(.*?)^[ \t]*```[ \t]*$", re.M | re.S | re.I)
INLINE = re.compile(r"`([^`\n]{1,160})`")
CALL_NAME = re.compile(r"\b(?:def|class)\s+([A-Za-z_]\w*)\b")


def parse_calls(text):
    try:
        node = ast.parse(textwrap.dedent(text).strip())
    except (SyntaxError, ValueError):
        return
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        name = EV.name_of(call.func)
        keywords = sorted({arg.arg for arg in call.keywords if arg.arg})
        if name and keywords:
            yield name, tuple(keywords)


def observations(issue):
    normalized = issue.replace("\r\n", "\n")
    frames = [(path.replace("\\", "/"), int(line), name) for path, line, name in FRAME.findall(normalized)]
    cells = [*FENCE.findall(normalized), *INLINE.findall(normalized)]
    try:
        cells.extend(item.source for item in doctest.DocTestParser().get_examples(normalized))
    except ValueError:
        pass
    calls = list(dict.fromkeys(call for cell in cells for call in parse_calls(cell)))
    return frames, calls


def implementation_path(path):
    p = PurePosixPath(path)
    return p.suffix == ".py" and not ({"test", "tests", "testing"} & set(p.parts[:-1])) and not (
        p.name.startswith("test_") or p.name.endswith("_test.py") or p.name == "conftest.py")


def snapshot_paths(db, snapshot):
    return {row[0] for row in db.execute("SELECT path FROM snapshot_file_memberships WHERE snapshot_id=?", (snapshot,))
            if implementation_path(row[0])}


def lookup_trace(paths, frames):
    return [(reported, line, name, matches) for reported, line, name in frames
            if (matches := {path for path in paths if reported == path or reported.endswith("/" + path)})]


def definition_signature(fn):
    names = {field.arg for field in (*fn.args.args, *fn.args.kwonlyargs)}
    return names - {"self", "cls"}


def spelling(qname, requested):
    tail = requested.rsplit(".", 1)[-1]
    if qname.rsplit(".", 1)[-1] == tail:
        return True
    return bool(tail[0].isupper() and qname.rsplit(".", 2)[-2:] == [tail, "__init__"])


def matching_scope(name, requested):
    parts = requested.split(".")
    if len(parts) == 1 or not parts[-2][0].isupper():
        return True
    suffix = ".".join(parts[-2:])
    return name == suffix or name.endswith("." + suffix) or name.endswith("." + suffix + ".__init__")


def relevant_lines(lines, node, at=None):
    first = node.lineno
    signature_end = max(first, node.body[0].lineno - 1)
    head = list(range(first, min(signature_end, first + 5) + 1))
    focus = at if at is not None and first <= at <= node.end_lineno else min(first + 5, node.end_lineno)
    body = range(max(first, focus - 2), min(node.end_lineno, focus + 2) + 1)
    return [(n, lines[n - 1]) for n in sorted(set(head) | set(body))
            if lines[n - 1].strip() and len(lines[n - 1]) <= 300]


def consult(db, case, issue, checks):
    frames, calls = observations(issue)
    if not (frames or calls or checks):
        return {}, [], [], []
    snapshot = case["snapshot_id"]
    files = snapshot_paths(db, snapshot)
    traces = lookup_trace(files, frames)
    plan_requests = []
    for check in checks:
        scope = X.path_match(files, check["path"])
        hint = check["symbol"].strip(" `")
        terms = set(A["NAMES"].findall(check["when"] + " " + check["effect"])) - A["COMMON"]
        if scope and X.NAME.fullmatch(hint) and terms:
            plan_requests.append((hint, scope, terms - {hint.rsplit(".", 1)[-1]}))
    allowed_paths = {case["library"][i]["key"][0] for i in case["fallback"]}
    allowed_paths.update(path for _, _, _, paths in traces for path in paths)
    allowed_paths.update(path for check in checks for path in X.path_match(files, check["path"]))
    # All indexed functions of the requested name are eligible as controls.
    allowed_paths.update(path for path, qname in case["bound"]
                         if any(spelling(qname, name) for name, _ in calls))
    wanted = {name for _, _, name, _ in traces}
    wanted.update(name.rsplit(".", 1)[-1] for name, _ in calls)
    wanted.update(name.rsplit(".", 1)[-1] for name, _, _ in plan_requests)
    if not wanted:
        return {}, traces, calls, plan_requests
    bindings = {}
    scoped_files = sorted(files & allowed_paths)
    for start in range(0, len(scoped_files), 64):
        for path, source in R.S163.sources_for(db, snapshot, scoped_files[start:start + 64]).items():
            if not source or not wanted.intersection(CALL_NAME.findall(source)):
                continue
            lines = source.splitlines()
            for qname, variants in R.definitions(source).items():
                names = qname.split(".")
                leaf = names[-1]
                constructor = leaf == "__init__" and len(names) > 1 and names[-2] in wanted
                if leaf not in wanted and not constructor:
                    continue
                anchor = (path, qname)
                relevant = []
                for fn in variants:
                    indexed = {line for _, line, name, traced_paths in traces if path in traced_paths
                               and name == leaf and fn.lineno <= line <= fn.end_lineno}
                    excerpt = relevant_lines(lines, fn, max(indexed) if indexed else None)
                    if not excerpt:
                        continue
                    body = "\n".join(lines[fn.lineno - 1:fn.end_lineno])
                    relevant.append({"params": definition_signature(fn), "frame_lines": indexed,
                                     "source": excerpt, "terms": set(A["NAMES"].findall(body)) - A["COMMON"]})
                if relevant:
                    bindings[anchor] = relevant
    return bindings, traces, calls, plan_requests


def nomination(entries, traces, calls, named):
    found = {}

    def add(matches, label, priority):
        if len(matches) != 1:
            return
        key, definition = matches[0]
        if key not in found or priority < found[key][0]:
            found[key] = priority, definition, label

    for n, (_, line, leaf, paths) in enumerate(traces):
        candidates = [(key, definition) for key, rows in entries.items() if key[0] in paths
                      and key[1].rsplit(".", 1)[-1] == leaf for definition in rows]
        exact = [(key, definition) for key, definition in candidates if line in definition["frame_lines"]]
        add(exact or candidates, "trace", (0 if exact else 1, -n))
    for symbol, params in calls:
        requested = set(params)
        candidates = [(key, definition) for key, rows in entries.items()
                      if spelling(key[1], symbol) and matching_scope(key[1], symbol)
                      for definition in rows if requested <= definition["params"]]
        add(candidates, "signature", (2, -len(params)))
    for symbol, scope, terms in named:
        candidates = [(key, definition) for key, rows in entries.items() if key[0] in scope
                      and (key[1] == symbol or key[1].endswith("." + symbol))
                      for definition in rows if terms & definition["terms"]]
        add(candidates, "planned_name", (3, 0))
    return found


def materialize(case, key, definition):
    path, name = key
    label = "SOURCE_" + R.letter_id(len(case["library"]) + 1)
    rows = definition["source"]
    rendered = "\n".join(f"{n}: {line}" for n, line in rows)
    case["library"].append({"key": list(key), "id": label, "source_lines": [n for n, _ in rows],
                           "text": f"{label} {path}::{name}\n{rendered}\n\n"})
    return len(case["library"]) - 1


def substitute(case, base, incoming, values, pinned, ranks):
    cards = case["library"]
    out = list(base)
    present = {A["key"](cards[i]) for i in out}
    moves = []
    protected = set(pinned)
    for key, index, kind in incoming:
        if key in present:
            continue
        before = A["best_evidence"](out, values)
        choices = sorted(range(len(case["fallback"]), len(out)), reverse=True,
                         key=lambda slot: (cards[out[slot]]["key"][0] == key[0],
                                           ranks.get(A["key"](cards[out[slot]]), len(ranks)), slot))
        for slot in choices:
            old = out[slot]
            if old in protected:
                continue
            out[slot] = index
            after = A["best_evidence"](out, values)
            if any(b < a for a, b in zip(before, after)):
                out[slot] = old
                continue
            removed = A["key"](cards[old])
            present.remove(removed)
            present.add(key)
            protected.add(index)
            moves.append({"in": list(key), "out": list(removed), "kind": kind, "slot": slot})
            break
    return out, moves


def evaluate(db, case, raw, prior, chosen, checks):
    assert raw["snapshot_id"] == case["snapshot_id"]
    search = X.Search(case)
    bound = {tuple(item) for item in case["bound"]}
    ranks = {A["key"](card): n for n, card in enumerate(case["library"][:len(bound)])}
    assert ranks.keys() == bound
    case["library"].extend(prior["extra"])
    start = len(case["library"])
    definitions, traces, calls, requests = consult(db, case, raw["issue"], checks)
    all_nominees = {"indexed": nomination({key: v for key, v in definitions.items() if key in bound}, traces, calls, []),
                    "expanded": nomination(definitions, traces, calls, []),
                    "with_plan": nomination(definitions, traces, calls, requests)}
    present = P.visibility(case, chosen)
    cards, lists = {}, {}
    for mode, nominations in all_nominees.items():
        picks = []
        for key, (_, definition, kind) in sorted(nominations.items(), key=lambda item: (item[1][0], item[0])):
            if key in present:
                continue
            ident = key, tuple(n for n, _ in definition["source"])
            if ident not in cards:
                cards[ident] = materialize(case, key, definition)
            picks.append((key, cards[ident], kind))
        lists[mode] = picks
    values = A["plan_evidence"](case["library"], set(chosen) | set(cards.values()), search,
                                A["scope_requirements"](search, checks))
    proved = {i for note in prior["evidence"]["new_evidence"] for i in note["promoted"]}
    tables, changes = {"baseline": chosen}, {}
    for mode, incoming in lists.items():
        tables[mode], changes[mode] = substitute(case, chosen, incoming, values, proved, ranks)
        assert len(P.visibility(case, tables[mode])) == len(chosen)
    return {"tables": tables, "moves": changes, "extra": case["library"][start:],
            "tracebacks": len(traces), "call_shapes": len(calls), "checked_definitions": len(definitions),
            "nominees": {name: len(items) for name, items in lists.items()}}


def run(out):
    baseline, widened, gate = A["references"]()
    plans = X.frozen_rows(PRIOR, "plan")
    source = R.read_jsonl(P.SOURCE / "rows.jsonl")
    paths = {"runner": Path(__file__), "admission": Path(A["__file__"]), "plan": PRIOR / "plan.jsonl",
             "scope": A["REFERENCE"] / "rows.jsonl", "gate": A["REFERENCE"] / "missing-evidence-sensitivity-freeze.json",
             "source": P.SOURCE / "rows.jsonl"}
    R.freeze_json(out / "manifest.json", {"experiment": EXP, "tasks": len(source), "new_model_requests": 0,
        "issue_executions": 0, "sha256": {k: P.file_hash(path) for k, path in paths.items()}})
    dest = out / "rows.jsonl"
    done = R.read_jsonl(dest)
    assert done.keys() <= source.keys() == plans.keys() == baseline.keys()
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((iid for iid in sorted(source) if iid not in done), len(done) + 1):
            case = P.source_case(iid, source)
            chosen = widened[iid]["tables"]["paired"] if iid in gate else baseline[iid]["tables"]["new_evidence"]
            result = evaluate(db, case, R.read_packet("local", iid), baseline[iid], chosen, plans[iid]["checks"])
            S.append(dest, {"iid": iid, **result})
            if n % 50 == 0 or n == len(source):
                rss = F.memguard.check(X.RAM_MIB, iid)
                print(f"admission {n}/{len(source)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    assert R.read_jsonl(dest).keys() == source.keys()
    R.freeze_json(out / "rows-freeze.json", {"tasks": len(source), "rows_sha256": P.file_hash(dest)})


def score(out):
    rows = X.frozen_rows(out, "rows")
    baseline, _, _ = A["references"]()
    source = R.read_jsonl(P.SOURCE / "rows.jsonl")
    gold = R.read_jsonl(R.SOURCES["gold"])
    totals, details = Counter(), []
    for iid, record in rows.items():
        case = P.source_case(iid, source)
        bound = set(map(tuple, case["bound"]))
        case["library"].extend([*baseline[iid]["extra"], *record["extra"]])
        truth = set(map(tuple, gold[iid]["targets"]))
        base = truth & P.visibility(case, record["tables"]["baseline"])
        totals.update(tasks=1, gold=len(truth), baseline=len(base), tracebacks=record["tracebacks"],
                      call_shapes=record["call_shapes"], checked_definitions=record["checked_definitions"])
        arm_results = {}
        for arm, moves in record["moves"].items():
            visible = P.visibility(case, record["tables"][arm])
            new = truth & visible
            assert len(visible) == len(record["tables"]["baseline"])
            totals.update({arm: len(new), arm + "_added": len(new - base), arm + "_lost": len(base - new),
                           arm + "_changed": bool(moves), arm + "_nominations": record["nominees"][arm],
                           arm + "_swaps": len(moves), arm + "_outside_index": sum(tuple(move["in"]) not in bound for move in moves),
                           arm + "_outside_index_gold": len((new - base) - bound)})
            arm_results[arm] = sorted(new)
        details.append({"iid": iid, "prior": sorted(base), "arms": arm_results})
    assert (totals["tasks"], totals["gold"], totals["baseline"]) == (299, 321, 233)
    R.freeze_json(out / "coverage.json", {"summary": dict(totals), "cases": details})
    print(json.dumps(totals, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    run(args.out)
    score(args.out)


if __name__ == "__main__":
    main()
