"""Rank frozen exchanges by issue observations verifiable in the shown source."""

from __future__ import annotations

import argparse
import ast
import doctest
import gc
import json
import keyword
import re
import runpy
import sqlite3
import textwrap
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


HERE = Path(__file__).resolve()
PRIOR_RUNNER = HERE.with_name("2026-12-08-s3-redundant-seat-review.py")
OLD = runpy.run_path(str(PRIOR_RUNNER))
P, F, R, S, X, H, T, M, REFERENCE = (OLD[name] for name in ("P", "F", "R", "S", "X", "H", "T", "M", "REFERENCE"))
SOURCE_TOOLS = M["OLD"]["E200"]["load"]("observations214", "2026-12-07-s3-source-bound-admission.py")
LOOKUP = M["LOOKUP"]
EXP = "214-s3-issue-fact-priority"
PRIOR = R.RUNS / "213-s3-redundant-seat-review/20261208-same-width"
ARMS = ("A", "B", "C", "D")
CODE = re.compile(r"\b[A-Z][A-Z_]{0,6}[0-9]{3,5}\b")
EXCEPTION = re.compile(r"^\s*(?:[\w.]+\.)?(?:[A-Za-z_]\w*(?:Error|Exception|Warning)):\s*([^\r\n]+)", re.M)
QUALIFIED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z")
GENERIC = frozenset(keyword.kwlist) | {"self", "cls", "args", "kwargs", "result", "value", "data", "x", "y", "f", "_"}


def named(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (head := named(node.value)):
        return head + "." + node.attr
    return ""


def issue_facts(text):
    text = text.replace("\r\n", "\n")
    result = {("diagnostic", word) for word in CODE.findall(text)}
    result.update(("message", match.strip()) for match in EXCEPTION.findall(text) if 8 <= len(match.strip()) <= 250)
    for path, line, name in SOURCE_TOOLS.FRAME.findall(text):
        result.add(("frame", path.replace("\\", "/"), int(line), name))
    inline = SOURCE_TOOLS.INLINE.findall(text)
    code = SOURCE_TOOLS.FENCE.findall(text)
    for part in inline:
        value = part.strip()
        if QUALIFIED.fullmatch(value) and len(value) >= 2 and value not in GENERIC:
            result.add(("symbol", value))
        elif value in {"_", "*", "**", r"\_"}:
            result.add(("literal", value))
    try:
        code.extend(item.source for item in doctest.DocTestParser().get_examples(text))
    except ValueError:
        pass
    for value in (*inline, *code):
        tree = LOOKUP.S169.parse(textwrap.dedent(value).strip())
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and type(node.value) is str and 1 <= len(node.value) <= 200:
                result.add(("literal", node.value))
            elif isinstance(node, ast.Call) and (name := named(node.func)) and name not in GENERIC and len(name) >= 2:
                result.add(("symbol", name))
            elif isinstance(node, ast.Attribute) and (name := named(node)):
                result.add(("symbol", name))
    return sorted(result)


def frame_matches(path, qname, visible, fact):
    _, reported, line, symbol = fact
    return line in visible and qname.rsplit(".", 1)[-1] == symbol and (reported == path or reported.endswith("/" + path))


def text_facts(card, facts):
    path, qname = card["key"]
    source = "\n".join(text for _, text in F.block_rows(card))
    visible = set(card["source_lines"])
    result = set()
    for fact in facts:
        kind, value = fact[:2]
        if kind == "frame":
            match = frame_matches(path, qname, visible, fact)
        elif kind in ("diagnostic", "symbol"):
            text = qname + "\n" + source if kind == "symbol" else source
            match = re.search(r"(?<![A-Za-z_0-9])" + re.escape(value) + r"(?![A-Za-z_0-9])", text)
        else:
            match = value in source
        if match:
            result.add(fact)
    return result


def definitions_for(sources, path, parsed):
    if path not in parsed:
        parsed[path] = R.definitions(sources.get(path) or "")
    return parsed[path]


def visible_syntax(card, source, parsed, index):
    path, qname = card["key"]
    visible = set(card["source_lines"])
    definitions = definitions_for(source, path, parsed)
    nodes = definitions.get(qname.replace(".<locals>.", "."), ())
    if len(nodes) != 1:
        nodes = [node for node in nodes if visible and min(visible) >= node.lineno and max(visible) <= node.end_lineno]
    if len(nodes) != 1:
        return None, [], []
    function = nodes[0]
    key = path, qname, function.lineno
    if key not in index:
        docs = {function.body[0].value} if isinstance(function.body[0], ast.Expr) and isinstance(function.body[0].value, ast.Constant) else set()
        syntax, strings = defaultdict(set), []
        for node in LOOKUP.S147.lexical(function.body, skip_comprehensions=True):
            if isinstance(node, (ast.Name, ast.Attribute)) and (name := named(node)):
                syntax[name].add(node.lineno)
                if isinstance(node, ast.Attribute):
                    syntax[node.attr].add(node.lineno)
            elif isinstance(node, ast.keyword) and node.arg:
                syntax[node.arg].add(node.lineno)
            elif isinstance(node, ast.Constant) and type(node.value) is str and node not in docs:
                strings.append((node.value, node.lineno, node.end_lineno))
        for arg in ast.walk(function.args):
            if isinstance(arg, ast.arg):
                syntax[arg.arg].add(arg.lineno)
        index[key] = syntax, strings
    syntax, strings = index[key]
    visible_names = {name: sorted(lines & visible) for name, lines in syntax.items() if lines & visible}
    if function.lineno in visible:
        visible_names[qname] = [function.lineno]
        visible_names[function.name] = [function.lineno]
    visible_strings = [(value, tuple(range(first, last + 1))) for value, first, last in strings
                       if all(line in visible for line in range(first, last + 1))]
    return (function.lineno, function.end_lineno), visible_names, visible_strings


def checked_facts(card, raw, source, parsed, index):
    path, qname = card["key"]
    span, names, strings = visible_syntax(card, source, parsed, index)
    if span is None:
        return {}
    proved = {}
    for fact in raw:
        kind, value = fact[:2]
        if kind == "frame":
            line = fact[2]
            if span[0] <= line <= span[1]:
                proved[fact] = [line]
        elif kind == "symbol":
            matched = {line for name, lines in names.items() if name == value or name.endswith("." + value) for line in lines}
            if matched:
                proved[fact] = sorted(matched)
        else:
            matched = {line for string, lines in strings for line in lines if (
                value in CODE.findall(string) if kind == "diagnostic" else value in string if kind == "message" else value == string)}
            if matched:
                proved[fact] = sorted(matched)
    return proved


def strength(facts):
    stronger = sum(fact[0] in {"frame", "diagnostic", "message"} for fact in facts)
    literal = sum(fact[0] == "literal" for fact in facts)
    return -stronger, -literal, -len(facts)


def self_check():
    issue = "Check `example`, `'_failed'`, E028, E109 and E123."
    text = ('def example():\n'
            '    """E109 describes the API."""\n'
            '    # E028 appears in a comment.\n'
            '    issues.append(Check("models.E123"))\n'
            '    return "_failed"\n')
    card = {"key": ["pkg/checks.py", "example"], "source_lines": [1, 2, 3, 4, 5],
            "text": "F1\n" + "\n".join(f"{n}: {line}" for n, line in enumerate(text.splitlines(), 1))}
    found = text_facts(card, issue_facts(issue))
    proved = checked_facts(card, found, {"pkg/checks.py": text}, {}, {})
    assert {("diagnostic", "E028"), ("diagnostic", "E109"), ("diagnostic", "E123")} <= found
    assert proved == {("diagnostic", "E123"): [4], ("symbol", "example"): [1], ("literal", "_failed"): [5]}
    card["source_lines"] = [1, 2, 3, 4]
    assert ("literal", "_failed") not in checked_facts(card, found, {"pkg/checks.py": text}, {}, {})
    return 3


def materials():
    ref, execution, records, interface, plans, terminal = OLD["artifacts"]()
    before = X.frozen_rows(PRIOR, "rows")
    assert before.keys() == ref.keys()
    return ref, execution, records, interface, plans, terminal, before


def hashes():
    return OLD["hashes"]() | {"214_runner": P.file_hash(HERE), "213_candidates": P.file_hash(PRIOR / "rows.jsonl"),
                              "source_clues": P.file_hash(Path(SOURCE_TOOLS.__file__))}


def one(db, iid, case, previous, prior, plan, interface, meter, terminal):
    search = X.Search(case)
    library = case["library"]
    ranks = {tuple(card["key"]): n for n, card in enumerate(library[:len(case["bound"])])}
    library.extend(prior["extra"])
    original = previous["reference"]
    issue = R.read_packet("local", iid)["issue"]
    units, _, new, evidence, best, ordered = OLD["proposed_cards"](case, search, ranks, issue, plan, original, previous["offered"])
    assert ordered == previous["with_evidence"]
    slots = previous["A_slots"] + previous["core_slots"]
    positions = {card: n for n, card in enumerate(ordered)}
    cues = issue_facts(issue)
    active = dict.fromkeys([*original, *ordered])
    raw = {i: text_facts(library[i], cues) for i in active}
    paths = sorted({library[i]["key"][0] for i, found in raw.items() if found})
    source = R.S163.sources_for(db, case["snapshot_id"], paths) if paths else {}
    parsed, index = {}, {}
    checked = {i: checked_facts(library[i], found, source, parsed, index) if found else {} for i, found in raw.items()}
    base_text = set().union(*(raw[i] for i in original))
    base_code = set().union(*(checked[i].keys() for i in original))
    text_new = {i: raw[i] - base_text for i in ordered}
    code_new = {i: checked[i].keys() - base_code for i in ordered}
    braid = {"B": sorted(ordered, key=lambda i: (*strength(text_new[i]), positions[i])),
             "C": sorted(ordered, key=lambda i: (*strength(code_new[i]), positions[i]))}
    braid["D"] = [i for i in braid["C"] if code_new[i]]
    arms = {"A": previous["arms"]["B"]}
    for arm, queue in braid.items():
        table, move, attempts = OLD["replace"](iid, case, original, queue, slots, best, evidence, units,
                                               new, meter, interface, terminal["estimate"])
        prompt, keys = T.render(iid, case, table, interface)
        estimate = meter.prompt(prompt)
        assert len(keys) == terminal["width"] and estimate <= terminal["estimate"]
        arms[arm] = {"table": table, "move": move, "estimate": estimate, "sha256": R.digest(prompt),
                     "counts": dict(attempts)}
    filed = {str(i): [{"fact": fact, "lines": checked[i].get(fact, [])} for fact in sorted(found)]
             for i, found in raw.items() if found}
    return {"iid": iid, "original": original, "observations": cues, "text_new": {str(i): sorted(f) for i, f in text_new.items() if f},
            "checked_new": {str(i): sorted(f) for i, f in code_new.items() if f}, "facts": filed,
            "orders": braid, "arms": arms}


def prepare(out, probes=()):
    ref, prior, records, interface, plans, terminal, before = materials()
    assert S.MODEL == "Qwen/Qwen3-8B"
    tests = self_check()
    ids = sorted(probes or records)
    path = out / "rows.jsonl" if out else None
    if not probes:
        R.freeze_json(out / "manifest.json", {"experiment": EXP, "sha256": hashes(), "ids": ids,
                      "issue_executions": 0, "model_requests": 0, "arms": list(ARMS), "self_checks": tests})
    saved = R.read_jsonl(path) if not probes else {}
    assert saved.keys() <= set(ids)
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate((key for key in ids if key not in saved), len(saved) + 1):
            case = P.source_case(iid, records)
            row = one(db, iid, case, before[iid], prior[iid], plans[iid]["checks"], interface, meter, terminal[iid])
            if probes:
                print(iid, len(row["observations"]), len(row["text_new"]), len(row["checked_new"]),
                      {a: bool(row["arms"][a]["move"]) for a in ARMS}, flush=True)
            else:
                S.append(path, row)
            del row, case
            gc.collect()
            M["announce"]("issue facts", n, len(ids), start, iid)
    if not probes:
        assert R.read_jsonl(path).keys() == set(ids)
        R.freeze_json(out / "rows-freeze.json", {"rows_sha256": P.file_hash(path), "tasks": len(ids)})


def score(out):
    manifest = P.read_json(out / "manifest.json")
    assert manifest["sha256"] == hashes() and manifest["experiment"] == EXP
    ref, prior, records, _, _, terminal, before = materials()
    rows = X.frozen_rows(out, "rows")
    assert rows.keys() == records.keys() == set(manifest["ids"])
    truth = R.read_jsonl(R.SOURCES["gold"])
    proof = P.read_json(PRIOR / "verification.json")["oracle_rows"]
    diagnostic = defaultdict(set)
    for row in proof:
        diagnostic[row["iid"]].add(tuple(row["target"]))
    counts, gains = Counter(), Counter()
    path = out / "scored.jsonl"
    done = R.read_jsonl(path)
    assert done.keys() <= rows.keys()
    for iid, row in rows.items():
        case = P.source_case(iid, records)
        case["library"].extend(prior[iid]["extra"])
        gold = set(map(tuple, truth[iid]["targets"]))
        reference = P.visibility(case, ref[iid]["tables"]["no_conflict"]) & gold
        assert row["arms"]["A"] == before[iid]["arms"]["B"]
        counts.update(tasks=1, gold=len(gold), ref=len(reference), has_observations=bool(row["observations"]),
                      literal_offer=bool(row["text_new"]), checked_offer=bool(row["checked_new"]),
                      literal_gold=len(P.visibility(case, [int(i) for i in row["text_new"]]) & (gold - reference)),
                      checked_gold=len(P.visibility(case, [int(i) for i in row["checked_new"]]) & (gold - reference)))
        hits, seats = {}, {}
        for arm in ARMS:
            got = row["arms"][arm]
            assert got["estimate"] <= terminal[iid]["estimate"]
            hits[arm] = P.visibility(case, got["table"]) & gold
            seats[arm] = sorted(hits[arm] & diagnostic[iid])
            from_original = hits[arm] - reference
            to_original = reference - hits[arm]
            counts.update({arm + "_coverage": len(hits[arm]), arm + "_added": len(from_original), arm + "_lost": len(to_original),
                           arm + "_moved": got["move"] is not None, arm + "_of_nine": len(seats[arm])})
        for arm, comp in (("B", "A"), ("C", "B"), ("D", "C"), ("D", "A")):
            label = f"{arm}_vs_{comp}"
            gains.update({label + "_added": len(hits[arm] - hits[comp]), label + "_lost": len(hits[comp] - hits[arm])})
        rec = {"iid": iid, "reference": sorted(reference), "covered": {arm: sorted(got) for arm, got in hits.items()},
               "original_nine": seats}
        if iid in done:
            assert json.loads(json.dumps(rec)) == done[iid]
        else:
            S.append(path, rec)
    assert (counts["tasks"], counts["gold"], counts["ref"], counts["A_coverage"]) == (299, 321, 235, 232)
    summary = {"counts": dict(counts), "comparisons": dict(gains), "ending_gate": all(
        counts["D_coverage"] > counts[r] for r in ("A_coverage", "B_coverage", "ref")),
        "model_requests": 0, "issue_executions": 0, "rows_sha256": P.file_hash(out / "rows.jsonl"),
        "scores_sha256": P.file_hash(path)}
    R.freeze_json(out / "summary.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "score"))
    cli.add_argument("--out", type=Path)
    cli.add_argument("--probe", nargs="*", default=[])
    args = cli.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    if args.stage == "prepare":
        assert args.out or args.probe
        prepare(args.out, args.probe)
    else:
        assert args.out and not args.probe
        score(args.out)


if __name__ == "__main__":
    main()
