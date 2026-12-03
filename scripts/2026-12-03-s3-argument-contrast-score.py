"""Score frozen candidate and visible-source differences without model calls."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("s172",ROOT/"scripts/2026-12-03-s3-argument-contrast.py")
S172=importlib.util.module_from_spec(spec)
spec.loader.exec_module(S172)
S162,S163,S140,S153,S155=S172.S162,S172.S163,S172.S140,S172.S153,S172.S155
ARMS=S172.ARMS


def identities(values):
    return {tuple(v[:2]) for v in values}


def diff(before,after):
    return {"total":len(after),"added":sorted(after-before),"evicted":sorted(before-after)}


def measures(rows):
    summary={}
    for arm in ARMS:
        board={k:sum(r[arm]["candidate_vs_baseline"][k] if k=="total"
                     else len(r[arm]["candidate_vs_baseline"][k]) for r in rows)
               for k in ("total","added","evicted")}
        visible={k:sum(r[arm]["visible_vs_baseline"][k] if k=="total"
                       else len(r[arm]["visible_vs_baseline"][k]) for r in rows)
                 for k in ("total","added","evicted")}
        summary[arm]={"candidate_vs_baseline":board,"visible_vs_baseline":visible}
    for metric in ("candidate","visible"):
        gains=sum(len(r[f"B_vs_A_{metric}"]["added"]) for r in rows)
        losses=sum(len(r[f"B_vs_A_{metric}"]["evicted"]) for r in rows)
        summary[f"B_vs_A_{metric}"]={"added":gains,"evicted":losses,"net":gains-losses}
    return summary


def score(out):
    sample=S162.jload(out/"sample.json")
    ids=sample["ids"]
    inputs,freeze=S162.frozen_stage(out,"preflight",ids)
    gold=S162.R159.frozen_gold(S162.REF159)
    replay,ref_freeze=S162.frozen_stage(S162.REF159,"replay",ids)
    old=S153.indexed(S162.REF125/"rows.jsonl")
    gold_sha=S153.text_hash(S162.REF159/"gold/rows.jsonl")
    assert ref_freeze["gold_sha256"]==gold_sha and set(gold)==set(old)==set(ids)
    path=out/"score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        packet=S163.artifact(out,"preflight",iid)
        meta=inputs[iid]
        assert S155.digest(packet)==meta["packet_sha256"]
        r,reference=S163.load_packet(packet),replay[iid]
        assert (r["snapshot_id"],r["window_order_sha256"])==(reference["snapshot_id"],reference["window_order_sha256"])
        targets=identities(reference["new_targets_window"])
        assert targets<=identities(gold[iid]["targets"])
        base=targets&identities(r["baseline_keys"])
        base_visible=targets&identities(r["baseline_visible"])
        prior=old[iid]["arms"]["B"]
        assert base==targets&identities(prior["cand"])
        prior_hits=targets&identities(prior["final"][:10])
        cands={arm:targets&identities([c["key"] for c in r["cards"][arm]]) for arm in ARMS}
        visible={arm:targets&identities(r["visible"][arm]) for arm in ARMS}
        assert all(visible[a]<=cands[a] for a in ARMS)
        item={"iid":iid,"targets":len(targets),"125_B_hits":len(prior_hits),"baseline_candidate_targets":len(base),
              "baseline_visible_targets":len(base_visible),"swapped":r["swapped"],"same_added":r["same_added"],
              "chosen":r["chosen"],"contrast_shown":r["contrast_shown"],"replay":r["replay"]}
        for arm in ARMS:
            item[arm]={"candidate_vs_baseline":diff(base,cands[arm]),"visible_vs_baseline":diff(base_visible,visible[arm]),
                       "visible_125_missed":sorted(visible[arm]-prior_hits)}
        item["B_vs_A_candidate"]=diff(cands["A"],cands["B"])
        item["B_vs_A_visible"]=diff(visible["A"],visible["B"])
        item=json.loads(json.dumps(item))
        if iid in done:
            assert item==done[iid],iid
        else:
            S140.append(path,item)
    rows=list(S153.indexed(path).values())
    assert len(rows)==len(ids)
    same=[r for r in rows if r["same_added"]]
    different=[r for r in rows if r["swapped"] and not r["same_added"]]
    summary={"tasks":len(rows),"targets":sum(r["targets"] for r in rows),"125_B_hits":sum(r["125_B_hits"] for r in rows),
             "baseline_candidate_targets":sum(r["baseline_candidate_targets"] for r in rows),
             "baseline_visible_targets":sum(r["baseline_visible_targets"] for r in rows),"all":measures(rows),
             "same_added":{"tasks":len(same),"results":measures(same)},
             "different_added":{"tasks":len(different),"results":measures(different)},
             "model_requests":0,"issue_executions":0}
    summary["coverage_gate_met"]=summary["all"]["B_vs_A_visible"]["net"]>0
    S153.freeze_file(path.with_name("freeze.json"),{**summary,"rows_sha256":S153.text_hash(path),
                     "preflight_sha256":freeze["rows_sha256"],"gold_sha256":gold_sha})
    print(json.dumps(summary,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    score(args.outdir)


if __name__=="__main__":
    main()
