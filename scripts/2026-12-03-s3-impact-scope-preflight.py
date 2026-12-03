"""Freeze blinded judgments, pack the common prompt, and score evidence coverage."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
from collections import Counter
from contextlib import closing
from pathlib import Path
import importlib.util


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s165", ROOT / "scripts/2026-12-03-s3-impact-scope.py")
S165 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S165)
S163, S162, S140, S153, S155 = S165.S163, S165.S162, S165.S140, S165.S153, S165.S155
S125 = S165.load("s125", "2026-11-26-s3-multiquery-rerank.py")
BASE_CANDIDATES = S162.REF125.parent / "20261126-candidates/candidates.jsonl"
CAP = 1127346
MAX_OUTPUT = 128
SYSTEM = S125.SYSTEM
PREFIX = {
    "name": 'Choose up to 10 Python functions that need editing. Use function IDs, most likely first. Return only {"locations":[1,2]}.\n',
    "scenario": 'Choose up to 10 Python functions that need editing. Use function IDs or scenario group IDs, most likely first. A scenario group selects its function only when that source location controls the required changes and preserves any stated behavior. Return only {"locations":[1,"G1"]}.\n',
}


def evidence_rows(out, ids):
    metadata, blind = S162.frozen_stage(out, "blind", ids)
    path = out / "review/judgments.json"
    decisions = S162.jload(path)
    accepted = {}
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for item in decisions["verified"]:
            iid = item["iid"]
            slot = S163.artifact(out, "blind", iid)
            assert S155.digest(slot) == metadata[iid]["packet_sha256"]
            record = S163.load_packet(slot)
            issue = S162.normalized(record["issue"])
            assert all(S162.normalized(q) in issue for q in item["issue_quotes"]), iid
            if item["group"] is not None:
                group = next(g for g in record["groups"] if g["id"] == item["group"])
                sites = [s for s in group["sites"] if s["id"] in item["sites"]]
                assert len(sites) == len(item["sites"]) >= 2, iid
                assert any(p["line"] in item["processing_lines"] for p in group["processing"]), iid
                key, span = group["callee"], group["span"]
            else:
                packet = S162.load_packet(S163.OFFLINE, iid)
                member = [m for m in packet["members"].values() if m["key"] == item["callee"]]
                assert len(member) == 1, iid
                key, span = member[0]["key"], member[0]["span"]
                sites = item["manual_sites"]
                assert len(sites) >= 2, iid
            paths = item["evidence"]
            assert set(paths) <= set(record["files"]) and all(span[0] <= line <= span[1] for line in item["processing_lines"])
            sources = S163.sources_for(db, record["snapshot_id"], list(paths))
            lines = {p: source.splitlines() for p,source in sources.items()}
            support = [[p, line, lines[p][line-1]] for p in paths for line in paths[p]]
            block = {**item, "callee": key, "span": span, "calls": sites, "support": support}
            accepted.setdefault(iid, []).append(block)
    target = out / "review/evidence.json"
    S153.freeze_file(target, accepted)
    freeze = {"judgment_sha256": S153.text_hash(path), "candidate_rows_sha256": blind["rows_sha256"],
              "evidence_sha256": S153.text_hash(target), "tasks_with_evidence": len(accepted),
              "verified_groups": sum(map(len, accepted.values())),
              "new_groups": sum(not r["known_example"] for groups in accepted.values() for r in groups)}
    S153.freeze_file(path.with_name("freeze.json"), freeze)
    return accepted, freeze


def token_meter(tokenizer_path, cands, history, issues):
    baseline = {}
    for iid, row in cands.items():
        prompt = S125.build_prompt(issues[iid], S125.present(row["cand"]["B"], iid))
        original = history[iid]
        assert S165.S162.S146.sha(prompt) == original["prompt_sha256"], iid
        baseline[iid] = prompt
    actual = {i: int(row["prompt_tokens"]) for i,row in history.items()}
    if tokenizer_path is not None:
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(tokenizer_path))

        def raw(text):
            chat = (f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{text}<|im_end|>\n"
                    "<|im_start|>assistant\n<think>\n\n</think>\n\n")
            return len(tokenizer.encode(chat, add_special_tokens=False).ids)

        residual = {iid: actual[iid] - raw(p) for iid,p in baseline.items()}
        offset = max(0,max(residual.values()))
        method = {"meter": "qwen_tokenizer_with_largest_observed_positive_offset",
                  "sha256": S155.digest(tokenizer_path), "residual_min": min(residual.values()),
                  "residual_max": max(residual.values()), "offset": offset}
        return lambda t: raw(t) + offset, method

    factor = max(actual[iid] / S140.m.estimate(prompt) for iid,prompt in baseline.items())
    return lambda t: math.ceil(factor * S140.m.estimate(t)), {
        "meter": "repository_estimator_scaled_by_largest_125_B_actual_ratio", "factor": factor}


def render(arm, issue, candidates, groups):
    return PREFIX[arm] + json.dumps({"issue":issue, "candidates":candidates, "scenario_groups":groups},
                                  ensure_ascii=False, separators=(",",":"))


def build_groups(review, proposed):
    groups = []
    for g in review:
        key = tuple(g["callee"])
        if key not in proposed:
            proposed[key] = {"path":key[0],"qname":key[1],"lines":g["span"],"source":""}
        calls = [
            {"at": [*s["caller"],s["line"]], "args":s["arguments"],"control":s["guards"],"source":s["call"]}
            if "caller" in s else {"at":[s["path"], *s["lines"]],"source":s["binding"]}
            for s in g["calls"]]
        groups.append({"id": f"G{len(groups)+1}", "key":key, "calls":calls, "source":g["support"]})
    return groups


def fit(issue, base, review, allowance, count):
    proposed = {(c["path"], c["qname"]): {"path":c["path"], "qname":c["qname"],
                "lines":c["lines"], "source":c["source"]} for c in base}
    groups = build_groups(review, proposed)
    catalog = [{"id":i, **c} for i,c in enumerate(proposed.values(),1)]
    by_key = {key:c["id"] for key,c in zip(proposed, catalog)}
    routes = {}
    for group in groups:
        key = group.pop("key")
        group["function"] = by_key[key]
        routes[group["id"]] = group["function"]
    while True:
        prompts = {a:render(a,issue,catalog,groups) for a in PREFIX}
        estimates = {a:count(p) for a,p in prompts.items()}
        if max(estimates.values()) <= allowance:
            return {"prompts":prompts,"estimates":estimates,"candidates":catalog,
                    "group_routes":routes,"groups_shown":len(groups)}
        reducible = [c for c in catalog if len(c["source"].splitlines()) > 1]
        if reducible:
            candidate = max(reducible, key=lambda r:len(r["source"]))
            kept = candidate["source"].splitlines()[:-1]
            candidate["source"] = "\n".join(kept)
            candidate["lines"] = [candidate["lines"][0],candidate["lines"][0] + len(kept)-1]
        elif groups:
            # Keep the confirmed function in the directory even when the
            # supporting call set does not fit the inference budget.
            group = groups.pop()
            routes.pop(group["id"])
        else:
            raise ValueError("Full issue and candidate directory exceed the allocated token budget")


def build_prompt_stage(out, tokenizer_path):
    ids = S162.jload(out / "sample.json")["ids"]
    verified, review = evidence_rows(out, ids)
    path = out / "prompts/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    baseline = {r["iid"]:r for r in S153.jsonl(S162.REF125 / "requests.jsonl") if r["stage"]=="B" and r["status"]=="ok"}
    cands = S153.indexed(BASE_CANDIDATES)
    issues = S153.load_issues(ids)
    assert set(ids) == set(baseline) == set(cands)
    count, meter = token_meter(tokenizer_path,cands,baseline,issues)
    S153.freeze_file(path.with_name("meter.json"), {**meter, "token_cap":CAP, "max_output":MAX_OUTPUT,
                     "candidate_sha256":S153.text_hash(BASE_CANDIDATES), "evidence_sha256":review["evidence_sha256"]})
    budget = CAP - len(ids)*MAX_OUTPUT
    old_input = sum(int(r["prompt_tokens"]) for r in baseline.values())
    done = S153.clean_stage(path,ids)
    for iid in ids:
        dest = S163.artifact(out,"prompts",iid)
        if iid in done:
            assert S155.digest(dest) == done[iid]["packet_sha256"]
            continue
        allowance = int(baseline[iid]["prompt_tokens"])*budget//old_input
        listed = S125.present(cands[iid]["cand"]["B"],iid)
        packet = fit(issues[iid],listed,verified.get(iid,[]),allowance,count)
        assert len(packet["candidates"]) >= len({(c["path"],c["qname"]) for c in listed})
        digest = S163.write_packet(dest,packet)
        S140.append(path,{"iid":iid,"packet_sha256":digest,"groups_shown":packet["groups_shown"],
                          "estimates":packet["estimates"],"allowance":allowance,
                          "keys":[[r["path"],r["qname"]] for r in packet["candidates"]]})
    rows = S153.indexed(path)
    assert set(rows)==set(ids)
    totals = {a:sum(r["estimates"][a] for r in rows.values())+len(ids)*MAX_OUTPUT for a in PREFIX}
    assert max(totals.values()) <= CAP
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":len(rows),"rows_sha256":S153.text_hash(path),
                       "review_sha256":S153.text_hash(out/"review/freeze.json"),"reserved_total":totals,
                       "budget":CAP, "groups_shown":sum(r["groups_shown"] for r in rows.values()),
                       "median_input":{a:statistics.median(r["estimates"][a] for r in rows.values()) for a in PREFIX}})


def score(out):
    ids = S162.jload(out / "sample.json")["ids"]
    prompt_rows, prompts = S162.frozen_stage(out,"prompts",ids)
    source_rows, source = S162.frozen_stage(out,"blind",ids)
    review = S162.jload(out/"review/freeze.json")
    evidence = S162.jload(out/"review/evidence.json")
    assert prompts["review_sha256"] == S153.text_hash(out/"review/freeze.json")
    assert review["candidate_rows_sha256"]==source["rows_sha256"] and review["evidence_sha256"]==S153.text_hash(out/"review/evidence.json")
    gold = S162.R159.frozen_gold(S162.REF159)
    replay, rf = S162.frozen_stage(S162.REF159,"replay",ids)
    ghash = S153.text_hash(S162.REF159/"gold/rows.jsonl")
    assert rf["gold_sha256"]==ghash
    old = S153.indexed(S162.REF125/"rows.jsonl")
    assert set(gold)==set(old)==set(ids)
    path=out/"score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        s,r = source_rows[iid],replay[iid]
        assert (s["snapshot_id"],s["window_order_sha256"]) == (r["snapshot_id"],r["window_order_sha256"])
        targets=set(map(tuple,r["new_targets_window"]))
        assert targets <= set(map(tuple,gold[iid]["targets"]))
        ref=old[iid]["arms"]["B"]
        old_final=list(dict.fromkeys(map(tuple,ref["final"][:10])))
        prior=targets&set(old_final)
        base=targets&set(map(tuple,ref["cand"]))
        confirmed=list(dict.fromkeys(tuple(x["callee"]) for x in evidence.get(iid,[])))
        annotated=targets&set(confirmed)
        prepend=list(dict.fromkeys([*confirmed,*old_final]))[:10]
        realized=targets&set(prepend)
        reachable=targets&set(map(tuple,prompt_rows[iid]["keys"]))
        item={"iid":iid,"target_window":sorted(targets),"125_hits":sorted(prior),"125_candidates_hits":sorted(base),
              "verified":confirmed,"verified_targets":sorted(annotated),"confirmed_125_missed":sorted(annotated-prior),
              "confirmed_outside_125":sorted(annotated-base),"possible_eviction":sorted(prior-realized),
              "gains_if_prepend":sorted(realized-prior),"ceiling":min(10,len(reachable)),"reachable_targets":sorted(reachable),
              "base_ceiling":min(10,len(base))}
        item=json.loads(json.dumps(item))
        if iid in done:
            assert item==done[iid]
        else:
            S140.append(path,item)
    rows=S153.indexed(path)
    totals={k:sum(len(r[k]) for r in rows.values()) for k in
            ("target_window","125_hits","verified_targets","confirmed_125_missed","confirmed_outside_125","possible_eviction","gains_if_prepend")}
    totals.update({k:sum(r[k] for r in rows.values()) for k in ("ceiling","base_ceiling")})
    totals.update(tasks=len(rows),prompt_rows_sha256=prompts["rows_sha256"],score_rows_sha256=S153.text_hash(path),
                  gold_sha256=ghash, evidence=review,token_cap=CAP, reserved_total=prompts["reserved_total"],
                  passed=review["new_groups"]>0 and totals["confirmed_125_missed"]>0 and totals["ceiling"]>195
                         and prompts["groups_shown"]==review["verified_groups"],model_requests=0,issue_executions=0)
    S153.freeze_file(path.with_name("freeze.json"),totals)
    print(json.dumps(totals,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir",required=True,type=Path)
    parser.add_argument("--tokenizer",type=Path)
    args=parser.parse_args()
    S162.memguard.watch()
    build_prompt_stage(args.outdir,args.tokenizer)
    score(args.outdir)


if __name__=="__main__":
    main()
