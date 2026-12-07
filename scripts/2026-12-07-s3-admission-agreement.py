"""Require direct-issue and generated-plan evidence to agree on a local swap."""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
import runpy


A = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-plan-preserving-admission.py")))
X, P, F, R, S, PRIOR = (A[name] for name in ("X", "P", "F", "R", "S", "PRIOR"))
SOURCE = R.RUNS / "206-s3-plan-preserving-admission/20261207-same-width"
EXP = "208-s3-admission-agreement"


def clause_scores(case, search, records, indices):
    def weight(terms):
        return round(sum(search.weight.get(term, 0) for term in sorted(terms)), 10)

    candidates = set(A["key"](case["library"][index]) for index in indices)
    scores = {key: [] for key in candidates}
    for check in records:
        scope = X.path_match(search.paths, check["path"])
        names = X.NAME.findall(check["symbol"])
        hint = names[0] if names else ""
        when = set(X.TOKENIZE(check["when"]))
        effect = set(X.TOKENIZE(check["effect"]))
        left, right = when - effect, effect - when
        for key in candidates:
            if scope and key[0] not in scope:
                scores[key].append((0, 0, 0))
                continue
            exact = int(bool(hint and (key[1] == hint or key[1].endswith("." + hint))))
            matches = [(weight(when & terms), weight(effect & terms),
                        min(weight(left & terms), weight(right & terms)))
                       for _, terms in search.blocks.get(key, [])]
            balanced, combined = max(((balance, round(a + b, 10)) for a, b, balance in matches), default=(0, 0))
            scores[key].append((exact, balanced, combined))
    return scores


def compare(before, after):
    gain = sum(new > old for old, new in zip(before, after))
    loss = sum(new < old for old, new in zip(before, after))
    return gain, loss


def resolve(table, proposals, library, scores, evidence, *, no_conflict):
    selected = list(table)
    present = {A["key"](library[index]) for index in table}
    accepted = []
    for slot, contender in enumerate(proposals):
        incumbent = table[slot]
        if incumbent == contender:
            continue
        current = A["key"](library[incumbent])
        challenger = A["key"](library[contender])
        gain, loss = compare(scores[current], scores[challenger])
        if not gain or (no_conflict and loss) or challenger in present:
            continue
        before = A["best_evidence"](selected, evidence)
        selected[slot] = contender
        after = A["best_evidence"](selected, evidence)
        if any(new < old for old, new in zip(before, after)):
            selected[slot] = incumbent
            continue
        present.remove(current)
        present.add(challenger)
        accepted.append({"slot": slot, "out": list(current), "in": list(challenger),
                         "better_checks": gain, "weaker_checks": loss})
    assert len(present) == len(selected)
    return selected, accepted


def evaluate(case, previous, row, plan):
    search = X.Search(case)
    case["library"].extend(previous["extra"])
    old = row["tables"]["baseline"]
    proposed = row["tables"]["within_file"]
    core_size = len(case["fallback"])
    assert old[:core_size] == proposed[:core_size] == case["fallback"]
    requirements = A["scope_requirements"](search, plan)
    active = set(old) | set(proposed)
    evidence = A["plan_evidence"](case["library"], active, search, requirements)
    scores = clause_scores(case, search, plan, active)
    any_plan, one = resolve(old, proposed, case["library"], scores, evidence, no_conflict=False)
    unanimous, all_checks = resolve(old, proposed, case["library"], scores, evidence, no_conflict=True)
    return {"tables": {"baseline": old, "any_plan": any_plan, "no_conflict": unanimous},
            "moves": {"any_plan": one, "no_conflict": all_checks},
            "offered": sum(a != b for a, b in zip(old, proposed))}


def run(out):
    previous, _, _ = A["references"]()
    proposals = X.frozen_rows(SOURCE, "rows")
    plans = X.frozen_rows(PRIOR, "plan")
    sources = R.read_jsonl(P.SOURCE / "rows.jsonl")
    paths = {"runner": Path(__file__), "source": P.SOURCE / "rows.jsonl", "plan": PRIOR / "plan.jsonl",
             "proposals": SOURCE / "rows.jsonl", "admission": Path(A["__file__"])}
    R.freeze_json(out / "manifest.json", {"experiment": EXP, "new_model_requests": 0, "issue_executions": 0,
        "tasks": len(sources), "sha256": {field: P.file_hash(path) for field, path in paths.items()}})
    dest = out / "rows.jsonl"
    done = R.read_jsonl(dest)
    assert done.keys() <= proposals.keys() == plans.keys() == sources.keys()
    start = time.monotonic()
    for n, iid in enumerate((i for i in sorted(sources) if i not in done), len(done) + 1):
        case = P.source_case(iid, sources)
        record = evaluate(case, previous[iid], proposals[iid], plans[iid]["checks"])
        S.append(dest, {"iid": iid, **record})
        if n % 50 == 0 or n == len(sources):
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"agreement {n}/{len(sources)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    assert R.read_jsonl(dest).keys() == sources.keys()
    R.freeze_json(out / "rows-freeze.json", {"tasks": len(sources), "rows_sha256": P.file_hash(dest)})


def score(out):
    rows = X.frozen_rows(out, "rows")
    previous, _, _ = A["references"]()
    sources = R.read_jsonl(P.SOURCE / "rows.jsonl")
    gold = R.read_jsonl(R.SOURCES["gold"])
    totals, details = Counter(), []
    for iid, row in rows.items():
        case = P.source_case(iid, sources)
        case["library"].extend(previous[iid]["extra"])
        truth = set(map(tuple, gold[iid]["targets"]))
        original = row["tables"]["baseline"]
        before = P.visibility(case, original) & truth
        totals.update(tasks=1, gold=len(truth), baseline=len(before), offered=row["offered"])
        arms = {}
        for arm, moves in row["moves"].items():
            table = row["tables"][arm]
            visible = P.visibility(case, table)
            assert len(table) == len(visible) == len(original) in (25, 26)
            current = visible & truth
            totals.update({arm: len(current), arm + "_added": len(current-before), arm + "_lost": len(before-current),
                           arm + "_changed": bool(moves), arm + "_swaps": len(moves)})
            arms[arm] = sorted(current)
        details.append({"iid": iid, "prior": sorted(before), "arms": arms})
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
