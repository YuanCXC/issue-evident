"""Pilot a ten-function output contract on unchanged 165 candidate prompts."""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import time
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run165", ROOT / "scripts/2026-12-03-s3-impact-scope-run.py")
R165 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R165)
S162, S163, S125, S140, S153, S155 = R165.S162, R165.S163, R165.S125, R165.S140, R165.S153, R165.S155
RUNS = S162.RUNS / "165-s3-impact-scope"
FROZEN = RUNS / "20261203T101845-offline"
PRIOR = RUNS / "20261203T104052-arms"
EXPERIMENT = "166-s3-exact-ten"
SEED = 16620261203
N = 12
SLOTS = 10
ARM = "delivery"
INSTRUCTION = (
    "根据 issue 和源码，按最可能需要修改的顺序选出恰好 10 个函数。"
    "返回一个 JSON 对象，唯一字段 `locations` 是包含 10 个不同候选整数 ID 的数组。\n"
)


class ObjectPairs(list):
    """Keep duplicate JSON keys observable during validation."""


def decode(text, ids):
    try:
        obj = json.loads(text, object_pairs_hook=ObjectPairs)
    except (ValueError, TypeError):
        return [None]*SLOTS, None, ["invalid_json"]
    if not isinstance(obj,ObjectPairs):
        return [None]*SLOTS, None, ["invalid_envelope"]
    locations = [v for k,v in obj if k=="locations"]
    if len(locations)!=1 or type(locations[0]) is not list:
        return [None]*SLOTS, None, ["invalid_envelope"]
    entries = locations[0]
    errors = []
    if len(obj)!=1:
        errors.append("invalid_envelope")
    if len(entries)!=SLOTS:
        errors.append("too_few" if len(entries)<SLOTS else "too_many")
    seen = set()
    slots = []
    kinds = set()
    for item in entries:
        if type(item) is not int:
            kinds.add("not_an_integer")
        elif item not in ids:
            kinds.add("outside_candidates")
        elif item in seen:
            kinds.add("duplicate_id")
        else:
            seen.add(item)
            slots.append(item)
            continue
        slots.append(None)
    errors.extend(sorted(kinds))
    return (slots+[None]*SLOTS)[:SLOTS], len(entries), errors


def prepare(out):
    ids = S162.jload(FROZEN/"sample.json")["ids"]
    frozen, manifest = S162.frozen_stage(FROZEN,"prompts",ids)
    pool = sorted(i for i,r in frozen.items() if not r["groups_shown"])
    assert len(pool)==296
    chosen = sorted(random.Random(SEED).sample(pool,N))
    out.mkdir(parents=True,exist_ok=True)
    path = out/"inputs/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    sha = S162.S146.sha
    sample = {
        "experiment":EXPERIMENT,"ids":chosen,"seed":SEED,"pool":len(pool),
        "input_rows_sha256_165":manifest["rows_sha256"],"runner_sha256":S153.text_hash(Path(__file__)),
        "instruction":INSTRUCTION,"model":S125.MODEL,"system":R165.P.SYSTEM,
        "temperature":0.3,"max_tokens":R165.P.MAX_OUTPUT,"enable_thinking":False,"response_format":"json_object",
        "planned_requests":N,
    }
    S153.freeze_file(out/"sample.json",sample)
    done = S153.clean_stage(path,chosen)
    for iid in chosen:
        original = S163.artifact(FROZEN,"prompts",iid)
        assert S155.digest(original)==frozen[iid]["packet_sha256"]
        data = S163.load_packet(original)
        old = data["prompts"]["name"]
        prefix = R165.P.PREFIX["name"]
        assert old.startswith(prefix) and data["groups_shown"]==0
        body = old[len(prefix):]
        prompt = INSTRUCTION+body
        contents = json.loads(body)
        assert contents["candidates"]==data["candidates"] and not contents["scenario_groups"]
        keys = {c["id"]:[c["path"],c["qname"]] for c in data["candidates"]}
        assert len(keys)==len(data["candidates"]) and len(keys)>=SLOTS and len({tuple(k) for k in keys.values()})==len(keys)
        # The retained body is identical. Only the instruction token estimate
        # changes, and the service reports the actual usage after inference.
        estimate = data["estimates"]["name"]+S140.m.estimate(prompt)-S140.m.estimate(old)
        row = {"iid":iid,"prompt":prompt,"prompt_sha256":sha(prompt),"body_sha256":sha(body),
               "old_prompt_sha256":sha(old),"estimated_tokens":estimate,
               "candidate_order":list(keys),"keys":{str(k):v for k,v in keys.items()}}
        if iid in done:
            assert row==done[iid],iid
        else:
            S140.append(path,row)
    rows = S153.indexed(path)
    assert set(rows)==set(chosen)
    freeze = {"tasks":N,"rows_sha256":S153.text_hash(path),"sample_sha256":S153.text_hash(out/"sample.json"),
              "estimated_input":sum(r["estimated_tokens"] for r in rows.values()),
              "reserved_output":N*R165.P.MAX_OUTPUT}
    S153.freeze_file(path.with_name("freeze.json"),freeze)
    print(json.dumps(freeze),flush=True)


def run(out):
    sample = S162.jload(out/"sample.json")
    inputs, freeze = S162.frozen_stage(out,"inputs",sample["ids"])
    assert freeze["sample_sha256"]==S153.text_hash(out/"sample.json") and len(inputs)==N
    path = out/"delivery/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path,sample["ids"])
    client = R165.Client(out)
    started = time.monotonic()
    try:
        for n,iid in enumerate(sample["ids"],1):
            if iid in done:
                continue
            r = inputs[iid]
            assert S162.S146.sha(r["prompt"])==r["prompt_sha256"]
            e = client.once(iid,ARM,r["prompt"],r["estimated_tokens"])
            slots,count,reasons = decode(e.get("text",""),set(r["candidate_order"]))
            if e["status"]!="ok":
                reasons = ["request_error"]
            complete = not reasons
            S140.append(path,{"iid":iid,"request_id":e["request_id"],"status":e["status"],
                              "prompt_tokens":e.get("prompt_tokens"),"completion_tokens":e.get("completion_tokens"),
                              "finish_reason":e.get("finish_reason"),"submitted":count,"slots":slots,
                              "complete":complete,"failures":reasons,
                              "copied_first_ten":complete and slots==r["candidate_order"][:SLOTS]})
            S153.progress("delivery",n,N,iid,started)
    finally:
        client.close()
    assert set(client.by_pair)=={(iid,ARM) for iid in inputs}
    assert set(S153.indexed(path))==set(inputs)
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":N,"rows_sha256":S153.text_hash(path),
                     "requests":len(client.by_pair),"requests_sha256":S153.text_hash(out/"requests.jsonl")})


def score(out):
    sample = S162.jload(out/"sample.json")
    ids = sample["ids"]
    inputs,_ = S162.frozen_stage(out,"inputs",ids)
    delivery,df = S162.frozen_stage(out,"delivery",ids)
    assert S153.text_hash(out/"requests.jsonl")==df["requests_sha256"]
    preflight = FROZEN/"score/rows.jsonl"
    previous = PRIOR/"rows.jsonl"
    assert S153.text_hash(preflight)==S162.jload(preflight.with_name("freeze.json"))["score_rows_sha256"]
    assert S153.text_hash(previous)==S162.jload(PRIOR/"summary.json")["rows_sha256"]
    baseline = S153.indexed(preflight)
    old_165 = S153.indexed(previous)
    path = out/"rows.jsonl"
    done = S153.clean_stage(path,ids)
    for iid in ids:
        src, d = inputs[iid], delivery[iid]
        targets = set(map(tuple,baseline[iid]["target_window"]))
        keys = {int(k):tuple(v) for k,v in src["keys"].items()}
        picks = [keys[i] if i is not None else None for i in d["slots"]]
        row = {**d,"window_targets":sorted(targets),"hits":sorted(targets&set(picks)),
               "order_first_ten_hits":sorted(targets&{keys[i] for i in src["candidate_order"][:SLOTS]}),
               "125_B_hits":baseline[iid]["125_hits"],"165_A_hits":old_165[iid]["arms"]["name"]["hits"]}
        row = json.loads(json.dumps(row))
        if iid in done:
            assert row==done[iid],iid
        else:
            S140.append(path,row)
    rows = S153.indexed(path)
    totals = {k:sum(len(r[k]) for r in rows.values()) for k in
              ("window_targets","hits","order_first_ten_hits","125_B_hits","165_A_hits")}
    complete = sum(r["complete"] for r in rows.values())
    report = {**totals,"tasks":len(rows),"complete":complete,"requests":df["requests"],"issue_executions":0,
              "copied_first_ten":sum(r["copied_first_ten"] for r in rows.values()),
              "failures":dict(Counter(k for r in rows.values() for k in r["failures"])),
              "status":dict(Counter(r["status"] for r in rows.values())),
              "prompt_tokens":sum(r["prompt_tokens"] or 0 for r in rows.values()),
              "completion_tokens":sum(r["completion_tokens"] or 0 for r in rows.values()),
              "interface_frozen":complete==N,"rows_sha256":S153.text_hash(path)}
    S153.freeze_file(out/"summary.json",report)
    if report["interface_frozen"]:
        S153.freeze_file(out/"interface.json",{
            "experiment":EXPERIMENT,"instruction":INSTRUCTION,"output_field":"locations",
            "required_unique_candidate_integer_ids":SLOTS,"model":sample["model"],"system":sample["system"],
            "temperature":sample["temperature"],"max_tokens":sample["max_tokens"],
            "enable_thinking":sample["enable_thinking"],"response_format":sample["response_format"],
            "summary_sha256":S153.text_hash(out/"summary.json"),
            "validated_tasks":N,
        })
    print(json.dumps(report,indent=2),flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("prepare","run","score","all"))
    p.add_argument("--outdir",required=True,type=Path)
    args = p.parse_args()
    S162.memguard.watch()
    if args.stage in {"prepare","all"}:
        prepare(args.outdir)
    if args.stage in {"run","all"}:
        run(args.outdir)
    if args.stage in {"score","all"}:
        score(args.outdir)


if __name__=="__main__":
    main()
