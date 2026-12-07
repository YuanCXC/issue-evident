"""Replay frozen inspection plans with syntax-checked operation matching."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import runpy


G = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("2026-12-07-s3-evidence-seeded-plans.py"))))
E, X, P, F, R, S = G.E, G.X, G.P, G.F, G.R189, G.S125
BRANCH = re.compile(r"^(?:if|elif|while)\s+(.+?):?$", re.DOTALL)


def parse_operation(text):
    text = text.strip().strip("`").strip()
    if header := BRANCH.fullmatch(text):
        text = header.group(1).rstrip(":").strip()
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError):
        return None
    if len(body) == 1:
        return body[0].value if isinstance(body[0], ast.Expr) else body[0]
    return None


def has_operation(pattern, actual, *, receiver=False):
    if pattern is None:
        return False
    if receiver:
        pattern = pattern.func if isinstance(pattern, ast.Call) else pattern
        return ast.unparse(pattern) == ast.unparse(actual)
    signature = ast.unparse(pattern)
    if isinstance(pattern, ast.stmt):
        return signature == ast.unparse(actual)
    return any(ast.unparse(part) == signature for part in E.EV.lexical(actual)
               if isinstance(part, (ast.expr, ast.keyword)))


def exact_matches(index, check, scope, original):
    first, result, alternative = (parse_operation(check.get(key,"")) for key in ("when","effect","reject"))
    if first is None or (result is None and alternative is None):
        return {}
    if result is not None and alternative is not None and ast.unparse(result) == ast.unparse(alternative):
        alternative = None
    left, right, excluded = (set(X.TOKENIZE(check.get(key,""))) for key in ("when","effect","reject"))
    relation = check.get("relation", "any")
    filtered = {}
    for key, facts in index.facts.items():
        if key in original or (scope and key[0] not in scope):
            continue
        supporting = []
        for fact, start, stop, subjects in facts:
            if relation != "any" and relation != fact.kind:
                continue
            if not (left & start and (right | excluded) & stop):
                continue
            if not has_operation(first,fact.first):
                continue
            receiver = fact.kind == "handoff"
            if has_operation(result,fact.second,receiver=receiver):
                supporting.append((fact,start,stop,subjects))
            elif has_operation(alternative,fact.second,receiver=receiver):
                supporting.append((fact,start,stop-right,subjects))
        if supporting:
            filtered[key] = tuple(supporting)
    return filtered


def replay_case(db, case, checks):
    search = X.Search(case)
    scope_and_ranks = [(check,X.path_match(search.paths,check["path"]),search.rank(check,coupled=True)[0])
                       for check in checks]
    paths = {name for _,scope,_ in scope_and_ranks for name in (scope or search.paths)}
    files = R.S163.sources_for(db,case["snapshot_id"],sorted(paths)) if paths else {}
    index = E.EV.SourceEvidence(case,files,R.definitions,X.TOKENIZE)
    original = P.visibility(case,case["fallback"])
    count = len(case["library"])
    overlay = {}
    expanded = []
    notes = []
    for check, scope, ranking in scope_and_ranks:
        filtered = exact_matches(index,check,scope,original)
        checked = SimpleNamespace(facts=filtered,excerpt=index.excerpt)
        ranked, evidence = E.witness_rank(case,check,ranking,scope,checked,original,overlay,use_reject=True)
        expanded.append(ranked)
        notes.append(evidence)
    return {"table":X.pack(case,expanded)["keep"],"extra":case["library"][count:],"evidence":notes}


def sources(out):
    past = X.frozen_rows(G.PREVIOUS,"execution")
    plans = {"200":X.frozen_rows(G.PREVIOUS,"plan"),"201":X.frozen_rows(out/"sample","plan")}
    old = {"200":past,"201":X.frozen_rows(out,"execution-sample")}
    assert all(plans[version].keys()==old[version].keys() for version in plans)
    return plans, old


def run(seed_out, dest):
    plans, reference = sources(seed_out)
    index_file = P.SOURCE/"rows.jsonl"
    inputs = {"runner":Path(__file__),"witness":Path(E.EV.__file__),"executor":Path(E.__file__),
              "wide_index":index_file,"200_plans":G.PREVIOUS/"plan.jsonl",
              "201_plans":seed_out/"sample/plan.jsonl","200_execution":G.PREVIOUS/"execution.jsonl",
              "201_execution":seed_out/"execution-sample.jsonl"}
    R.freeze_json(dest/"manifest.json",{"inputs":{name:P.file_hash(path) for name,path in inputs.items()},
        "tasks":{name:len(group) for name,group in plans.items()},"new_model_requests":0,"issue_executions":0})
    records = R.read_jsonl(index_file)
    queue = [(version,iid) for version,group in plans.items() for iid in sorted(group)]
    rows_path = dest/"rows.jsonl"
    done = R.read_jsonl(rows_path,"row_id")
    assert done.keys() <= {version+":"+iid for version,iid in queue}
    start = time.monotonic()
    with closing(sqlite3.connect(S.P0.DB,uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n,(version,iid) in enumerate(((v,i) for v,i in queue if v+":"+i not in done),len(done)+1):
            case = P.source_case(iid,records)
            result = replay_case(db,case,plans[version][iid]["checks"])
            assert len(result["table"])==len(reference[version][iid]["tables"]["new_evidence"])
            S.append(rows_path,{"row_id":version+":"+iid,"iid":iid,"plan_version":version,**result})
            if n%50==0 or n==len(queue):
                rss = F.memguard.check(X.RAM_MIB,iid)
                print(f"replayed {n}/{len(queue)} rss={rss:.0f} MiB cache={len(S.P0.Pool._cache)} "
                      f"elapsed={time.monotonic()-start:.1f}s",flush=True)
    assert len(R.read_jsonl(rows_path,"row_id"))==len(queue)
    R.freeze_json(dest/"rows-freeze.json",{"rows_sha256":P.file_hash(rows_path),"tasks":len(queue)})


def score(seed_out,dest):
    _, reference = sources(seed_out)
    rows_path = dest/"rows.jsonl"
    assert P.read_json(dest/"rows-freeze.json")["rows_sha256"]==P.file_hash(rows_path)
    rows = R.read_jsonl(rows_path,"row_id")
    records = R.read_jsonl(P.SOURCE/"rows.jsonl")
    gold = R.read_jsonl(R.SOURCES["gold"])
    counts = {name:Counter() for name in reference}
    details = []
    for row in rows.values():
        version, iid = row["plan_version"], row["iid"]
        case = P.source_case(iid,records)
        strict = {**case,"library":[*case["library"],*row["extra"]]}
        original = reference[version][iid]
        common = {**case,"library":[*case["library"],*original["extra"]]}
        truth = {tuple(k) for k in gold[iid]["targets"]}
        found = P.visibility(strict,row["table"])
        lexical = P.visibility(common,original["tables"]["new_text"])
        previous = P.visibility(common,original["tables"]["new_evidence"])
        assert len(found)==len(lexical)==len(previous)
        extras = [strict["library"][i] for i in row["table"] if i>=len(case["library"])]
        added,removed = (found-previous)&truth,(previous-found)&truth
        counts[version].update(tasks=1,gold=len(truth),weak=len(previous&truth),lexical=len(lexical&truth),
                               strict=len(found&truth),added=len(added),removed=len(removed),
                               cards=len(extras),gold_cards=sum(tuple(c["key"]) in truth for c in extras),
                               candidate_changes=found!=previous,relative_to_lexical=found!=lexical)
        if added or removed:
            details.append({"iid":iid,"plan_version":version,"added":sorted(added),"removed":sorted(removed)})
    R.freeze_json(dest/"coverage.json",{"summary":{version:dict(c) for version,c in counts.items()},"changes":details})
    print(json.dumps(counts,indent=2),flush=True)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--seed-out",type=Path,required=True)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    F.memguard.watch(X.RAM_MIB)
    run(args.seed_out,args.out)
    score(args.seed_out,args.out)


if __name__=="__main__":
    main()
