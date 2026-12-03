"""Run the paired, frozen 171 prompts and score effects on unchanged candidates."""
from __future__ import annotations

import argparse
import importlib.util
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s171",ROOT/"scripts/2026-12-03-s3-issue-effect-excerpts.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
S168,R165,S162,S163,S140,S153,S155 = P.S168,P.R165,P.S162,P.S163,P.S140,P.S153,P.S155
ARMS = P.ARMS


def run(preflight,out):
    plan=S162.jload(preflight/"sample.json")
    ids=plan["ids"]
    inputs,freeze=S162.frozen_stage(preflight,"preflight",ids)
    _,scored=S162.frozen_stage(preflight,"score",ids)
    assert scored["preflight_rows_sha256"] == freeze["rows_sha256"]
    assert freeze["sample_sha256"] == S153.text_hash(preflight/"sample.json")
    assert plan["interface_sha256"] == S153.text_hash(P.INTERFACE)
    assert sum(bool(r["changed"]) for r in inputs.values()) > 0
    out.mkdir(parents=True,exist_ok=True)
    # Reserve the frozen prompt totals and the existing 168 output allowance.
    # The 125 budget and Recall@10 are historical comparison values here.
    arm_caps={a:freeze["prompt_tokens"][a]+len(ids)*plan["request_config"]["max_tokens"] for a in ARMS}
    R165.P.CAP=max(arm_caps.values())
    S153.freeze_file(out/"sample.json",{"ids":ids,"request_config":plan["request_config"],
                     "requests":2*len(ids),"arms":list(ARMS),"order":"alternate by sorted issue index",
                     "reserved_tokens_by_arm":arm_caps,"max_workers":R165.WORKERS,
                     "preflight_rows_sha256":freeze["rows_sha256"],"score_rows_sha256":scored["rows_sha256"],
                     "runner_sha256":S153.text_hash(Path(__file__))})
    path=out/"responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    client=R165.Client(out)
    started=time.monotonic()

    def one_pair(n,iid):
        file=S163.artifact(preflight,"preflight",iid)
        assert S155.digest(file)==inputs[iid]["packet_sha256"]
        p=S163.load_packet(file)
        assert p["prompt_tokens"]==inputs[iid]["tokens"]
        order=ARMS if n%2 else ARMS[::-1]
        row={"iid":iid,"changed":bool(p["changed"]),"order":order,"arms":{}}
        for arm in order:
            e=client.once(iid,arm,p["prompts"][arm],p["prompt_tokens"][arm])
            slots,submitted,failures=S168.decode(e.get("text",""),set(p["candidate_order"]))
            if e["status"]!="ok":
                failures={"request_error":1}
            row["arms"][arm]={
                "status":e["status"],"http":e.get("http"),"finish_reason":e.get("finish_reason"),
                "prompt_tokens":e.get("prompt_tokens"),"completion_tokens":e.get("completion_tokens"),
                "request_id":e["request_id"],"submitted":submitted,"complete":not failures,
                "copied_first_ten":not failures and slots==p["candidate_order"][:S168.SLOTS],
                "failures":failures,"slots":slots,"functions":[p["keys"][k] if k is not None else None for k in slots],
            }
        return row

    pool=ThreadPoolExecutor(max_workers=R165.WORKERS)
    try:
        jobs=[pool.submit(one_pair,n,iid) for n,iid in enumerate(ids,1) if iid not in done]
        for n,future in enumerate(as_completed(jobs),len(done)+1):
            row=future.result()
            S140.append(path,row)
            S153.progress("pairs",n,len(ids),row["iid"],started)
    finally:
        pool.shutdown(wait=True,cancel_futures=True)
        client.close()
    assert set(S153.indexed(path))==set(ids)
    assert set(client.by_pair)=={(i,a) for i in ids for a in ARMS}
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":len(ids),"rows_sha256":S153.text_hash(path),
                     "requests":len(client.by_pair),"requests_sha256":S153.text_hash(out/"requests.jsonl")})


def score(preflight,out):
    plan=S162.jload(out/"sample.json")
    ids=plan["ids"]
    responses,fr=S162.frozen_stage(out,"responses",ids)
    prior,fs=S162.frozen_stage(preflight,"score",ids)
    assert fs["rows_sha256"]==plan["score_rows_sha256"]
    assert S153.text_hash(out/"requests.jsonl")==fr["requests_sha256"]
    path=out/"rows.jsonl"
    done=S153.clean_stage(path,ids)
    for iid in ids:
        ref,row=prior[iid],responses[iid]
        assert ref["changed"]==row["changed"]
        targets=set(map(tuple,ref["targets"]))
        candidate=set(map(tuple,ref["candidate_targets"]))
        old=set(map(tuple,ref["125_B_hits"]))
        both={}
        result={"iid":iid,"changed":row["changed"],"targets":len(targets),"candidate_targets":len(candidate),
                "125_B_hits":len(old),"new_evidence_targets":ref["new_evidence_targets"],"arms":{}}
        for arm in ARMS:
            r=row["arms"][arm]
            hits=targets & {tuple(k) for k in r["functions"] if k is not None}
            assert hits<=candidate
            both[arm]=hits
            result["arms"][arm]={**r,"hits":sorted(hits),"gains_125":sorted(hits-old),"losses_125":sorted(old-hits)}
        result["B_gains"]=sorted(both["B"]-both["A"])
        result["B_losses"]=sorted(both["A"]-both["B"])
        result=json.loads(json.dumps(result))
        if iid in done:
            assert result==done[iid],iid
        else:
            S140.append(path,result)
    rows=list(S153.indexed(path).values())
    summary={"tasks":len(rows),"requests":fr["requests"],"issue_executions":0,"targets":fs["targets"],
             "125_B_hits":fs["125_B_hits"],"new_evidence_targets":fs["new_evidence_targets"],
             "rows_sha256":S153.text_hash(path),"arms":{},"subsets":{}}
    for arm in ARMS:
        rr=[r["arms"][arm] for r in rows]
        failures=Counter()
        for r in rr:
            failures.update(r["failures"])
        summary["arms"][arm]={"hits":sum(len(r["hits"]) for r in rr),"complete":sum(r["complete"] for r in rr),
                              "finish_length":sum(r["finish_reason"]=="length" for r in rr),
                              "status":dict(Counter(r["status"] for r in rr)),"failures":dict(failures),
                              "prompt_tokens":sum(r["prompt_tokens"] or 0 for r in rr),
                              "completion_tokens":sum(r["completion_tokens"] or 0 for r in rr),
                              "copied_first_ten":sum(r["copied_first_ten"] for r in rr)}
    for label,subset in (("all",rows),("changed",[r for r in rows if r["changed"]]),
                         ("common",[r for r in rows if not r["changed"]])):
        deltas=[len(r["B_gains"])-len(r["B_losses"]) for r in subset]
        summary["subsets"][label]={"tasks":len(subset),"targets":sum(r["targets"] for r in subset),
                                   "125_B_hits":sum(r["125_B_hits"] for r in subset),
                                   "hits":{a:sum(len(r["arms"][a]["hits"]) for r in subset) for a in ARMS},
                                   "B_gains":sum(len(r["B_gains"]) for r in subset),
                                   "B_losses":sum(len(r["B_losses"]) for r in subset),
                                   "up":sum(d>0 for d in deltas),"down":sum(d<0 for d in deltas),
                                   "tied":sum(d==0 for d in deltas)}
    S153.freeze_file(out/"summary.json",summary)
    print(json.dumps(summary,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("run","score","all"))
    p.add_argument("--preflight",required=True,type=Path)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    if args.stage in {"run","all"}:
        run(args.preflight,args.outdir)
    if args.stage in {"score","all"}:
        score(args.preflight,args.outdir)


if __name__=="__main__":
    main()
