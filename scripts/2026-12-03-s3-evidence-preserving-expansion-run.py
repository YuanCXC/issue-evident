"""Run 173 only after its frozen coverage opportunity is confirmed."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]


def load(name,filename):
    spec=importlib.util.spec_from_file_location(name,ROOT/"scripts"/filename)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P=load("s173","2026-12-03-s3-evidence-preserving-expansion.py")
R=load("r171","2026-12-03-s3-issue-effect-excerpts-run.py")
S162,S153,S140=P.S162,P.S153,P.S140


def outcome(preflight,out):
    ids=S162.jload(out/"sample.json")["ids"]
    before,pre=S162.frozen_stage(preflight,"preflight",ids)
    reference,gate=S162.frozen_stage(preflight,"score",ids)
    replay=S153.indexed(out/"rows.jsonl")
    summary=S162.jload(out/"summary.json")
    assert S153.text_hash(out/"rows.jsonl")==summary["rows_sha256"] and set(ids)==set(replay)
    path=out/"allocation/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        case=replay[iid]
        ref=reference[iid]
        old_hits=set(map(tuple,ref["125_B_hits"]))
        new_targets=set(map(tuple,ref["new_evidence_targets"]))
        old_candidates=set(map(tuple,ref["old_candidate_targets"]))
        assert not (new_targets&old_candidates)
        item={"iid":iid,"width":ref["width"],"new_evidence_targets":ref["new_evidence_targets"],
              "125_B_hits":ref["125_B_hits"],"token_cap":before[iid]["old_total"],"arms":{}}
        for a in P.ARMS:
            record=case["arms"][a]
            hits=set(map(tuple,record["hits"]))
            used=(record["prompt_tokens"]+record["completion_tokens"]
                  if record["prompt_tokens"] is not None and record["completion_tokens"] is not None else None)
            item["arms"][a]={"old_hits_retained":sorted(hits&old_hits),"old_hits_lost":sorted(old_hits-hits),
                              "new_card_hits":sorted(hits&new_targets),"old_card_gains":sorted((hits&old_candidates)-old_hits),
                              "budget_over":used>item["token_cap"] if used is not None else None,
                              "tokens":used}
        item["B_new_card_gains"]=sorted(set(map(tuple,case["B_gains"]))&new_targets)
        item["B_new_card_losses"]=sorted(set(map(tuple,case["B_losses"]))&new_targets)
        item=json.loads(json.dumps(item))
        if iid in done:
            assert item==done[iid],iid
        else:
            S140.append(path,item)
    rows=list(S153.indexed(path).values())
    assert len(rows)==len(ids)
    results={}
    for a in P.ARMS:
        rr=[r["arms"][a] for r in rows]
        results[a]={k:sum(len(s[k]) for s in rr) for k in ("old_hits_retained","old_hits_lost","new_card_hits","old_card_gains")}
        results[a].update(tokens=sum(s["tokens"] or 0 for s in rr),
                          observed_usage=sum(s["tokens"] is not None for s in rr),
                          over_cap=sum(s["budget_over"] is True for s in rr))
    totals={"tasks":len(rows),"wider_tasks":pre["expanded_tasks"],"new_targets":gate["new_evidence_targets"],
            "125_B_hits":gate["125_B_hits"],"125_B_tokens":pre["125_total"],"arms":results,
            "B_new_card_gains":sum(len(r["B_new_card_gains"]) for r in rows),
            "B_new_card_losses":sum(len(r["B_new_card_losses"]) for r in rows),
            "rows_sha256":S153.text_hash(path),"model_summary_sha256":S153.text_hash(out/"summary.json")}
    S153.freeze_file(path.with_name("freeze.json"),totals)
    print(json.dumps(totals,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("run","score","all"))
    p.add_argument("--preflight",required=True,type=Path)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    gate=S162.jload(args.preflight/"score/freeze.json")
    assert gate["gate_passed"],"No admissible new gold evidence or original card integrity failed"
    if args.stage in {"run","all"}:
        R.run(args.preflight,args.outdir)
    if args.stage in {"score","all"}:
        R.score(args.preflight,args.outdir)
        outcome(args.preflight,args.outdir)


if __name__=="__main__":
    main()
