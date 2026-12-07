"""Reallocate supplementary cards while retaining the shortlist's plan evidence."""
from __future__ import annotations

import argparse
import json
import keyword
import re
import time
from collections import Counter
from pathlib import Path
import runpy


W = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-scope-backoff-replay.py")))
X, P, F, R, S, PRIOR = (W[name] for name in ("X", "P", "F", "R", "S", "PRIOR"))
REFERENCE = R.RUNS / "205-s3-scope-backoff-replay/20261207-paired-scope"
EXP = "206-s3-plan-preserving-admission"
NAMES = re.compile(r"\b[A-Za-z_]\w*\b")
COMMON = set(keyword.kwlist) | {"self", "cls"}


def references():
    previous = X.frozen_rows(PRIOR, "execution")
    widened = X.frozen_rows(REFERENCE, "rows")
    gate = P.read_json(REFERENCE / "missing-evidence-sensitivity-freeze.json")
    assert gate["rows_sha256"] == P.file_hash(REFERENCE / "rows.jsonl")
    changed = set(gate["ids_205"])
    assert len(changed) == 125 and widened.keys() == previous.keys()
    return previous, widened, changed


def key(card):
    return tuple(card["key"])


def scope_requirements(search, checks):
    requests = []
    for check in checks:
        when = set(NAMES.findall(check["when"]))
        effect = set(NAMES.findall(check["effect"]))
        scoped = X.path_match(search.paths, check["path"])
        symbol = X.NAME.findall(check["symbol"])
        requests.append((scoped, symbol[0] if symbol else "", when - effect - COMMON, effect - when - COMMON))
    return requests


def plan_evidence(library, indices, search, requirements):
    def weight(terms):
        words = X.TOKENIZE(" ".join(sorted(terms)))
        return round(sum(search.weight.get(word, 0) for word in sorted(set(words))), 10)

    result = {}
    for index in indices:
        card = library[index]
        path, name = card["key"]
        terms = set(NAMES.findall(card["text"].split("\n", 1)[1]))
        values = []
        for scope, symbol, when, effect in requirements:
            if scope and path not in scope:
                values.extend((0, 0))
                continue
            exact = bool(symbol and (name == symbol or name.endswith("." + symbol)))
            balanced = min(weight(when & terms), weight(effect & terms))
            values.extend((int(exact), balanced))
        result[index] = tuple(values)
    return result


def best_evidence(table, values):
    return tuple(max(column) for column in zip(*(values[index] for index in table)))


def direct_order(table, core, library, ranked):
    core_ids = {key(library[index]) for index in core}
    requested = [index for index in ranked if key(library[index]) not in core_ids][:len(table) - len(core)]
    chosen = {key(library[index]) for index in requested}
    old = {key(library[index]) for index in table[len(core):]}
    fresh = iter([index for index in requested if key(library[index]) not in old])
    return [*core, *(index if key(library[index]) in chosen else next(fresh) for index in table[len(core):])]


def reassign(table, core, cards, order, values, protected, *, same_file=False):
    result = list(table)
    present = {key(cards[index]) for index in result}
    ranks = {key(cards[index]): pos for pos, index in enumerate(order)}
    moved = []
    for index in order:
        incoming = key(cards[index])
        if incoming in present:
            continue
        best = best_evidence(result, values)
        eligible = sorted(range(len(core), len(result)), key=lambda slot: ranks[key(cards[result[slot]])],
                          reverse=True)
        for slot in eligible:
            old = result[slot]
            outgoing = key(cards[old])
            if old in protected or ranks[incoming] >= ranks[outgoing] or (same_file and incoming[0] != outgoing[0]):
                continue
            result[slot] = index
            updated = best_evidence(result, values)
            if any(after < before for before, after in zip(best, updated)):
                result[slot] = old
                continue
            present.remove(outgoing)
            present.add(incoming)
            moved.append({"out": list(outgoing), "in": list(incoming), "slot": slot,
                          "prior_issue_rank": ranks[outgoing] + 1, "new_issue_rank": ranks[incoming] + 1,
                          "before": list(best), "after": list(updated)})
            break
        if ranks[incoming] >= max(ranks[key(cards[i])] for i in result[len(core):]):
            break
    return result, moved


def evaluate(case, original, base_table, checks):
    search = X.Search(case)
    order = list(range(len(case["bound"])))
    cards = case["library"]
    assert len({key(cards[index]) for index in order}) == len(order)
    cards.extend(original["extra"])
    core = case["fallback"]
    assert base_table[:len(core)] == core
    requests = scope_requirements(search, checks)
    active = set(base_table) | set(order)
    values = plan_evidence(cards, active, search, requests)
    proved = {card for note in original["evidence"]["new_evidence"] for card in note["promoted"]}
    direct = direct_order(base_table, core, cards, order)
    across, global_moves = reassign(base_table, core, cards, order, values, proved)
    local, local_moves = reassign(base_table, core, cards, order, values, proved, same_file=True)
    tables = {"baseline": base_table, "issue": direct, "preserve": across, "within_file": local}
    for table in tables.values():
        assert len(table) == len(P.visibility(case, table)) == len(base_table) in (25, 26)
        assert table[:len(core)] == core
    return {"tables": tables, "moves": {"preserve": global_moves, "within_file": local_moves},
            "evidence": {arm: list(best_evidence(table, values)) for arm, table in tables.items()}}


def run(out):
    previous, widened, gate = references()
    plans = X.frozen_rows(PRIOR, "plan")
    records = R.read_jsonl(P.SOURCE / "rows.jsonl")
    inputs = {"runner": Path(__file__), "source_index": P.SOURCE / "rows.jsonl", "plans": PRIOR / "plan.jsonl",
              "execution_200": PRIOR / "execution.jsonl", "execution_205": REFERENCE / "rows.jsonl",
              "gate_205": REFERENCE / "missing-evidence-sensitivity-freeze.json"}
    R.freeze_json(out / "manifest.json", {"experiment": EXP, "tasks": len(records),
        "hashes": {field: P.file_hash(path) for field, path in inputs.items()}, "new_model_requests": 0,
        "issue_executions": 0})
    destination = out / "rows.jsonl"
    done = R.read_jsonl(destination)
    assert done.keys() <= records.keys() == plans.keys() == previous.keys()
    start = time.monotonic()
    for n, iid in enumerate((iid for iid in sorted(records) if iid not in done), len(done) + 1):
        case = P.source_case(iid, records)
        baseline = widened[iid]["tables"]["paired"] if iid in gate else previous[iid]["tables"]["new_evidence"]
        row = evaluate(case, previous[iid], baseline, plans[iid]["checks"])
        S.append(destination, {"iid": iid, **row})
        if n % 50 == 0 or n == len(records):
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"admission {n}/{len(records)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    assert R.read_jsonl(destination).keys() == records.keys()
    R.freeze_json(out / "rows-freeze.json", {"tasks": len(records), "rows_sha256": P.file_hash(destination)})


def score(out):
    rows = X.frozen_rows(out, "rows")
    previous, _, _ = references()
    records = R.read_jsonl(P.SOURCE / "rows.jsonl")
    gold = R.read_jsonl(R.SOURCES["gold"])
    counts, details = Counter(), []
    for iid, row in rows.items():
        case = P.source_case(iid, records)
        case["library"].extend(previous[iid]["extra"])
        baseline = row["tables"]["baseline"]
        truth = set(map(tuple, gold[iid]["targets"]))
        before = P.visibility(case, baseline) & truth
        counts.update(tasks=1, gold=len(truth), baseline=len(before))
        result = {"iid": iid, "prior": sorted(before), "arms": {}}
        for arm in ("issue", "preserve", "within_file"):
            table = row["tables"][arm]
            visible = P.visibility(case, table)
            assert len(visible) == len(table) == len(baseline)
            current = visible & truth
            before_evidence, after_evidence = row["evidence"]["baseline"], row["evidence"][arm]
            lower = any(right < left for left, right in zip(before_evidence, after_evidence))
            assert arm == "issue" or not lower
            counts.update({arm: len(current), arm + "_added": len(current - before), arm + "_lost": len(before - current),
                           arm + "_changed": table != baseline, arm + "_evidence_loss": lower,
                           arm + "_changed_slots": sum(a != b for a, b in zip(table, baseline))})
            result["arms"][arm] = sorted(current)
        details.append(result)
    assert (counts["tasks"], counts["gold"], counts["baseline"]) == (299, 321, 233)
    report = {"summary": dict(counts), "cases": details}
    R.freeze_json(out / "coverage.json", report)
    print(json.dumps(report["summary"], indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    run(args.out)
    score(args.out)


if __name__ == "__main__":
    main()
