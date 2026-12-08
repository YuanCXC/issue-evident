"""Compare evidence-preserving admission with and without redundant core seats."""

from __future__ import annotations

import argparse
import gc
import json
import keyword
import runpy
import time
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve()
ROOT_RUNNER = HERE.with_name("2026-12-08-s3-boundary-admission-full.py")
FULL = runpy.run_path(str(ROOT_RUNNER))
P, F, R, S, X, H, T, M, REFERENCE = (FULL[key] for key in ("P", "F", "R", "S", "X", "H", "T", "M", "REFERENCE"))
ADMISSION = M["OLD"]["A206"]
EXP = "213-s3-redundant-seat-review"
HEAD = 20
ARMS = ("A", "B")
COMMON = frozenset(keyword.kwlist) | {"self", "cls", "None", "True", "False"}


def artifacts():
    old, evidence, records, interface = H["materials"](REFERENCE)
    plans = X.frozen_rows(H["PRIOR"], "plan")
    terminal = H["checked"](REFERENCE, REFERENCE / "terminal")["inputs"]
    assert records.keys() == old.keys() == evidence.keys() == plans.keys() == terminal.keys() and len(records) == 299
    return old, evidence, records, interface, plans, terminal


def hashes():
    inputs = {"runner": HERE, "reference_runner": ROOT_RUNNER, "candidate_source": P.SOURCE / "rows.jsonl",
              "reference": REFERENCE / "rows.jsonl", "reference_terminal": REFERENCE / "terminal/input-freeze.json",
              "plan": H["PRIOR"] / "plan.jsonl", "execution": H["PRIOR"] / "execution.jsonl", "interface": T.INTERFACE}
    return {name: P.file_hash(path) for name, path in inputs.items()}


def ranks(case, search, plans):
    scoped, global_, scopes = [], [], []
    for plan in plans:
        keys = X.path_match(search.paths, plan["path"])
        scopes.append(sorted(keys))
        for path, queue in ((plan["path"], scoped), ("", global_)):
            found, _ = search.rank({**plan, "path": path}, coupled=True)
            queue.append(X.unique_cards(case, found, len(search.blocks)))
    return scoped, global_, scopes


def matching_words(text):
    return set(ADMISSION["NAMES"].findall(text)) - COMMON


def tags(card, issue, requirements):
    path, qname = card["key"]
    code = matching_words(card["text"].split("\n", 1)[1])
    seen = {(-1, "issue", word) for word in issue & code}
    for n, (scope, hint, when, effect) in enumerate(requirements):
        if scope and path not in scope:
            sides = (("outside-trigger", when), ("outside-result", effect))
        else:
            sides = (("trigger", when), ("result", effect))
        for role, words in sides:
            seen.update((n, role, word) for word in words & code)
        if hint and (qname == hint or qname.endswith("." + hint)):
            side = "outside-name" if scope and path not in scope else "name"
            seen.add((n, side, hint))
    return seen


def proposed_cards(case, search, wide, issue, plans, original, offered):
    library = case["library"]
    requirements = ADMISSION["scope_requirements"](search, plans)
    issue_words = matching_words(issue)
    units = {i: tags(library[i], issue_words, requirements) for i in (*original, *offered)}
    present = Counter(unit for i in original for unit in units[i])
    new = {i: units[i] - present.keys() for i in offered}
    evidence = ADMISSION["plan_evidence"](library, units.keys(), search, requirements)
    before = ADMISSION["best_evidence"](original, evidence)

    def rank(i):
        seen = sorted(new[i])
        roles = {(plan, role.removeprefix("outside-")) for plan, role, _ in seen if plan >= 0}
        importance = sum(max((search.weight.get(word, 0) for word in X.TOKENIZE(value)), default=0)
                         for _, _, value in seen)
        return -len(roles), -round(importance, 9), wide.get(tuple(library[i]["key"]), len(wide)), i

    ordered = sorted((i for i in offered if new[i]), key=rank)
    return units, present, new, evidence, before, ordered


def available_slots(case, original, prior, units, present, wide):
    protected = {i for note in prior["evidence"]["new_evidence"] for i in note["promoted"]}
    core = len(case["fallback"])
    supplement, main = [], []
    for n, index in enumerate(original):
        if index in protected or any(present[unit] == 1 for unit in units[index]):
            continue
        key = tuple(case["library"][index]["key"])
        score = -wide.get(key, len(wide)), -n
        if n >= core:
            supplement.append((score, n))
        elif units[index]:
            main.append((score, n))
    return [n for _, n in sorted(supplement)], [n for _, n in sorted(main)]


def replace(iid, case, original, ordered, slots, before, evidence, units, new, meter, interface, cap):
    considered = Counter()
    for incoming in ordered:
        for slot in slots:
            considered["tries"] += 1
            table = list(original)
            table[slot] = incoming
            if any(a < b for a, b in zip(ADMISSION["best_evidence"](table, evidence), before)):
                considered["plan_evidence"] += 1
                continue
            prompt, _ = T.render(iid, case, table, interface)
            estimate = meter.prompt(prompt)
            if estimate > cap:
                considered["token_cap"] += 1
                continue
            proposed = {"slot": slot, "old": original[slot], "new": incoming,
                        "already_represented": sorted(units[original[slot]]), "new_units": sorted(new[incoming])}
            return table, proposed, considered
    return list(original), None, considered


def run_one(iid, case, checks, execution, original, interface, meter, terminal):
    search = X.Search(case)
    library = case["library"]
    wide = {tuple(card["key"]): n for n, card in enumerate(library[:len(case["bound"])])}
    scoped, unscoped, scopes = ranks(case, search, checks)
    library.extend(execution["extra"])
    old, ref_keys = T.render(iid, case, original, interface)
    assert R.digest(old) == terminal["sha256"] and len(ref_keys) == len(original) == terminal["width"]
    present = P.visibility(case, original)
    offered = sorted({idx for queue in (*scoped, *unscoped) for idx in queue[:HEAD]
                      if tuple(library[idx]["key"]) not in present})
    issue = R.read_packet("local", iid)["issue"]
    units, seen, new, evidence, before, ordered = proposed_cards(case, search, wide, issue, checks, original, offered)
    supplementary, core = available_slots(case, original, execution, units, seen, wide)
    measures = {}
    for arm, slots in (("A", supplementary), ("B", [*supplementary, *core])):
        table, move, counts = replace(iid, case, original, ordered, slots, before, evidence, units, new,
                                      meter, interface, terminal["estimate"])
        prompt, allowed = T.render(iid, case, table, interface)
        cost = meter.prompt(prompt)
        assert len(allowed) == len(ref_keys) and cost <= terminal["estimate"]
        assert set().union(*(units[idx] for idx in table)) >= seen.keys()
        assert sum(a != b for a, b in zip(table, original)) <= 1
        measures[arm] = {"table": table, "move": move, "counts": dict(counts), "sha256": R.digest(prompt), "estimate": cost}
    if measures["A"]["table"] != measures["B"]["table"]:
        assert measures["B"]["move"]["slot"] in core
    return {"iid": iid, "reference": original, "A_slots": supplementary, "core_slots": core,
            "scoped": scoped, "unscoped": unscoped, "scopes": scopes, "offered": offered, "with_evidence": ordered,
            "arms": measures}


def prepare(out):
    old, prior, records, interface, plans, terminal = artifacts()
    tasks = sorted(records)
    R.freeze_json(out / "manifest.json", {"experiment": EXP, "sha256": hashes(), "ids": tasks, "per_plan_head": HEAD,
        "max_exchanges_per_arm": 1, "model_requests": 0, "issue_executions": 0})
    meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)
    path = out / "rows.jsonl"
    saved = R.read_jsonl(path)
    assert saved.keys() <= records.keys()
    start = time.monotonic()
    for n, iid in enumerate((i for i in tasks if i not in saved), len(saved) + 1):
        case = P.source_case(iid, records)
        row = run_one(iid, case, plans[iid]["checks"], prior[iid], old[iid]["tables"]["no_conflict"],
                      interface, meter, terminal[iid])
        S.append(path, row)
        del case, row
        gc.collect()
        M["announce"]("review", n, len(tasks), start, iid)
    assert R.read_jsonl(path).keys() == records.keys()
    R.freeze_json(out / "rows-freeze.json", {"tasks": len(tasks), "rows_sha256": P.file_hash(path)})


def best_ranks(library, queues, targets):
    result = {}
    for queue in queues:
        for n, index in enumerate(queue, 1):
            key = tuple(library[index]["key"])
            if key in targets:
                result[key] = min(n, result.get(key, n))
    return result


def rank_band(rank):
    if rank is None:
        return "absent"
    return next((str(end) for end in (6, 20, 50, 100, 200) if rank <= end), "beyond_200")


def score(out):
    manifest = P.read_json(out / "manifest.json")
    assert manifest["sha256"] == hashes() and manifest["experiment"] == EXP
    old, prior, records, _, _, terminal = artifacts()
    rows = X.frozen_rows(out, "rows")
    assert rows.keys() == records.keys() == set(manifest["ids"])
    gold = R.read_jsonl(R.SOURCES["gold"])
    assert gold.keys() == rows.keys()
    path = out / "scored.jsonl"
    done = R.read_jsonl(path)
    totals, scoped_band, unscoped_band = Counter(), Counter(), Counter()
    for iid, row in rows.items():
        case = P.source_case(iid, records)
        library = case["library"]
        wide = {tuple(card["key"]) for card in library[:len(case["bound"])]}
        library.extend(prior[iid]["extra"])
        truth = set(map(tuple, gold[iid]["targets"]))
        original = row["reference"]
        assert original == old[iid]["tables"]["no_conflict"]
        before = P.visibility(case, original) & truth
        missed = truth - before
        pools = {name: P.visibility(case, row[name]) & missed for name in ("offered", "with_evidence")}
        inside, outside = (best_ranks(library, row[side], missed & wide) for side in ("scoped", "unscoped"))
        limits = set().union(*map(set, row["scopes"])) if row["scopes"] and all(row["scopes"]) else {p for p, _ in wide}
        scoped_band.update(rank_band(inside.get(key)) for key in missed & wide)
        unscoped_band.update(rank_band(outside.get(key)) for key in missed & wide)
        totals.update(tasks=1, gold=len(truth), ref=len(before), outside_reference=len(missed), missed_index=len(missed & wide),
                      excluded_scopes=sum(key[0] not in limits for key in missed & wide),
                      proposed_missed=len(pools["offered"]), novel_evidence_missed=len(pools["with_evidence"]),
                      available_core_slots=len(row["core_slots"]), core_slot_cases=bool(row["core_slots"]),
                      A_B_changed=row["arms"]["A"]["table"] != row["arms"]["B"]["table"],
                      case_core_exchange=row["arms"]["B"]["move"] is not None and row["arms"]["B"]["move"]["slot"] < len(case["fallback"]))
        hits = {}
        for arm in ARMS:
            selected = row["arms"][arm]
            assert selected["estimate"] <= terminal[iid]["estimate"]
            hits[arm] = P.visibility(case, selected["table"]) & truth
            totals.update({arm + "_coverage": len(hits[arm]), arm + "_added": len(hits[arm] - before),
                           arm + "_lost": len(before - hits[arm]), arm + "_changes": selected["move"] is not None})
        totals.update(B_vs_A_added=len(hits["B"]-hits["A"]), B_vs_A_lost=len(hits["A"]-hits["B"]))
        record = {"iid": iid, "reference": sorted(before), "coverage": {arm: sorted(value) for arm, value in hits.items()},
                  "offered_missed": sorted(pools["offered"]), "new_evidence_missed": sorted(pools["with_evidence"]),
                  "ranks_of_index_misses": [{"key": key, "scoped": inside.get(key), "unscoped": outside.get(key),
                                             "path_within_plan": key[0] in limits} for key in sorted(missed & wide)]}
        if iid not in done:
            S.append(path, record)
        else:
            assert json.loads(json.dumps(record)) == done[iid]
    assert (totals["tasks"], totals["ref"], totals["gold"], totals["missed_index"]) == (299, 235, 321, 63)
    result = {"counts": dict(totals), "scoped_rank": dict(scoped_band), "unscoped_rank": dict(unscoped_band),
              "numeric_gate": totals["B_coverage"] > max(totals["A_coverage"], totals["ref"]),
              "rows_sha256": P.file_hash(out / "rows.jsonl"), "scores_sha256": P.file_hash(path), "model_requests": 0,
              "issue_executions": 0}
    R.freeze_json(out / "summary.json", result)
    print(json.dumps(result, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "score"))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(M["RAM_MIB"])
    {"prepare": prepare, "score": score}[args.stage](args.out)


if __name__ == "__main__":
    main()
