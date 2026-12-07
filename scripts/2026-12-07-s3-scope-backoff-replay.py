"""Replay a frozen plan with conditional widening of its requested file scope."""
from __future__ import annotations

import argparse
import json
import keyword
import re
import time
from collections import Counter
from pathlib import Path
import runpy


E = runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-evidence-queries.py")))
X, P, F, R, S = (E[key] for key in ("X", "P", "F", "R189", "S125"))
PRIOR = R.RUNS / "200-s3-evidence-queries/20261207-executable-checks"
EXP = "205-s3-scope-backoff-replay"
IDENTIFIERS = re.compile(r"\b[A-Za-z_]\w*\b")


def identity(card):
    return tuple(card["key"])


def named(name, hint):
    return bool(hint and (name == hint or name.endswith("." + hint)))


def support(library, index, when, effect, weight):
    text = library[index]["text"].split("\n", 1)[1]
    spellings = set(IDENTIFIERS.findall(text))
    return tuple(round(sum(weight.get(token, 0) for token in sorted(set(X.TOKENIZE(" ".join(field & spellings))))), 10)
                 for field in (when, effect))


def revise(case, search, checks, previous, *, exact_symbol):
    library = case["library"]
    table = list(previous["tables"]["new_evidence"])
    limit = len(case["fallback"])
    identities = {identity(library[index]) for index in table}
    proved = {i for item in previous["evidence"]["new_evidence"] for i in item["promoted"]}
    required = [names[0] for check in checks if (names := X.NAME.findall(check["symbol"]))]
    recap = []
    slots = set()
    for check in checks:
        scope = X.path_match(search.paths, check["path"])
        symbols = X.NAME.findall(check["symbol"])
        hint = symbols[0] if symbols else ""
        when = set(IDENTIFIERS.findall(check["when"]))
        effect = set(IDENTIFIERS.findall(check["effect"]))
        common = set(keyword.kwlist) | {"self", "cls"}
        left, right = when - effect - common, effect - when - common
        if not scope or not left or not right:
            continue
        wide = search.rank({**check, "path": ""}, coupled=True)[0]
        direct = {key for key in search.blocks if named(key[1], hint)}
        replacements = []
        for index in wide:
            path, qname = key = identity(library[index])
            if key in identities or path in scope or (exact_symbol and (len(direct) != 1 or key not in direct)):
                continue
            evidence = support(library, index, left, right, search.weight)
            if min(evidence) > 0:
                replacements.append((evidence, index, key))
        swap = []
        for slot, index in enumerate(table[limit:], limit):
            path, qname = identity(library[index])
            if slot in slots or index in proved or path not in scope or any(named(qname, tag) for tag in required):
                continue
            provided = support(library, index, left, right, search.weight)
            for evidence, replacement, key in replacements:
                if evidence != provided and all(a >= b for a, b in zip(evidence, provided)):
                    margin = sum(evidence) - sum(provided)
                    swap.append(((named(key[1], hint), round(margin, 10), min(evidence), -replacement, slot),
                                 slot, replacement, key, provided, evidence))
        if swap:
            _, slot, replacement, key, provided, evidence = max(swap)
            old = identity(library[table[slot]])
            table[slot] = replacement
            identities.remove(old)
            identities.add(key)
            slots.add(slot)
            recap.append({"removed": list(old), "added": list(key), "before": list(provided), "after": list(evidence),
                          "path": check["path"], "symbol": hint})
    assert len(table) == len(identities) and table[:limit] == case["fallback"]
    return table, recap


def run(out):
    plans = X.frozen_rows(PRIOR, "plan")
    original = X.frozen_rows(PRIOR, "execution")
    records = R.read_jsonl(P.SOURCE / "rows.jsonl")
    R.freeze_json(out / "manifest.json", {"experiment": EXP, "tasks": len(plans), "new_model_requests": 0,
        "runner_sha256": P.file_hash(Path(__file__)), "plans_sha256": P.file_hash(PRIOR / "plan.jsonl"),
        "execution_sha256": P.file_hash(PRIOR / "execution.jsonl"),
        "source_sha256": P.file_hash(P.SOURCE / "rows.jsonl"), "issue_executions": 0})
    destination = out / "rows.jsonl"
    done = R.read_jsonl(destination)
    assert done.keys() <= plans.keys() == original.keys()
    start = time.monotonic()
    for n, iid in enumerate((iid for iid in sorted(plans) if iid not in done), len(done) + 1):
        case = P.source_case(iid, records)
        search = X.Search(case)
        previous = original[iid]
        case["library"].extend(previous["extra"])
        checks = plans[iid]["checks"]
        symbol, symbol_moves = revise(case, search, checks, previous, exact_symbol=True)
        paired, paired_moves = revise(case, search, checks, previous, exact_symbol=False)
        unscoped = X.pack(case, [search.rank({**check, "path": ""}, coupled=True)[0] for check in checks])["keep"]
        S.append(destination, {"iid": iid, "tables": {"symbol": symbol, "paired": paired, "unscoped": unscoped},
                               "moves": {"symbol": symbol_moves, "paired": paired_moves}})
        if n % 50 == 0 or n == len(plans):
            rss = F.memguard.check(X.RAM_MIB, iid)
            print(f"replay {n}/{len(plans)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-start:.1f}s", flush=True)
    assert R.read_jsonl(destination).keys() == plans.keys()
    R.freeze_json(out / "rows-freeze.json", {"tasks": len(plans), "rows_sha256": P.file_hash(destination)})


def score(out):
    rows = X.frozen_rows(out, "rows")
    original = X.frozen_rows(PRIOR, "execution")
    records = R.read_jsonl(P.SOURCE / "rows.jsonl")
    gold = R.read_jsonl(R.SOURCES["gold"])
    counts, details = Counter(), []
    for iid, row in rows.items():
        case = P.source_case(iid, records)
        case["library"].extend(original[iid]["extra"])
        truth = {tuple(loc) for loc in gold[iid]["targets"]}
        prior = P.visibility(case, original[iid]["tables"]["new_evidence"]) & truth
        counts.update(tasks=1, gold=len(truth), prior_200=len(prior))
        changed = {}
        for arm, table in row["tables"].items():
            current = P.visibility(case, table)
            assert len(table) == len(current) == len(original[iid]["tables"]["new_evidence"])
            found = current & truth
            moves = row["moves"].get(arm, [])
            counts.update({arm: len(found), arm + "_added": len(found - prior), arm + "_lost": len(prior - found),
                           arm + "_swaps": len(moves), arm + "_cases_swapped": bool(moves)})
            if found != prior:
                changed[arm] = {"added": sorted(found - prior), "lost": sorted(prior - found)}
        if changed:
            details.append({"iid": iid, "arms": changed})
    assert counts["gold"] == 321 and counts["prior_200"] == 232
    R.freeze_json(out / "coverage.json", {"summary": dict(counts), "cases": details})
    print(json.dumps(counts, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    run(args.out)
    score(args.out)


if __name__ == "__main__":
    main()
