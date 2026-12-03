"""Evaluate opaque string IDs while retaining the frozen 166 candidate content."""
from __future__ import annotations

import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s166", ROOT / "scripts/2026-12-03-s3-exact-ten.py")
S166 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S166)
S162, S140, S153, R165 = S166.S162, S166.S140, S166.S153, S166.R165
REFERENCE = S162.RUNS / "166-s3-exact-ten/20261203T121748-pilot"
EXPERIMENT = "168-s3-string-ids"
PROBES = ["django__django-16379", "django__django-16816"]
SLOTS = S166.SLOTS
STAGE = "string_ids"
TAGS = {i: f"LOC_{chr(64+i)}" for i in range(1,21)}
INSTRUCTION = (
    "根据 issue 和源码，按最可能需要修改的顺序选出恰好 10 个函数。"
    "逐字复制候选的 id。返回一个 JSON 对象，唯一字段 `locations` 是包含 10 个不同候选 ID 字符串的数组。\n"
)


def render(source, old_instruction):
    assert source["prompt"].startswith(old_instruction)
    body = source["prompt"][len(old_instruction):]
    content = json.loads(body)
    assert json.dumps(content, ensure_ascii=False, separators=(",", ":")) == body
    candidates = content["candidates"]
    assert [c["id"] for c in candidates] == source["candidate_order"]
    id_set = [TAGS[c["id"]] for c in candidates]
    assert len(id_set) == len(set(id_set)) and len(id_set) >= SLOTS
    assert all(label not in body for label in TAGS.values())
    for c in candidates:
        c["id"] = TAGS[c["id"]]
    prompt = INSTRUCTION + json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return prompt, id_set


def decode(text, allowed):
    try:
        obj = json.loads(text, object_pairs_hook=S166.ObjectPairs)
    except (ValueError, TypeError):
        return [None]*SLOTS, None, {"invalid_json": 1}
    if not isinstance(obj, S166.ObjectPairs):
        return [None]*SLOTS, None, {"invalid_envelope": 1}
    locations = [v for k,v in obj if k == "locations"]
    if len(locations) != 1 or type(locations[0]) is not list:
        return [None]*SLOTS, None, {"invalid_envelope": 1}
    submitted = locations[0]
    counts = Counter()
    if len(obj) != 1:
        counts["invalid_envelope"] += 1
    if len(submitted) != SLOTS:
        counts["too_few" if len(submitted)<SLOTS else "too_many"] += 1
    seen, valid = set(), []
    for item in submitted:
        if type(item) is not str:
            counts["non_string_id"] += 1
        elif item not in allowed:
            counts["outside_candidates"] += 1
        elif item in seen:
            counts["duplicate_id"] += 1
        else:
            seen.add(item)
            valid.append(item)
            continue
        valid.append(None)
    return (valid+[None]*SLOTS)[:SLOTS], len(submitted), dict(counts)


def prepare(out):
    sample = S162.jload(REFERENCE/"sample.json")
    inputs, source = S162.frozen_stage(REFERENCE,"inputs",sample["ids"])
    assert source["sample_sha256"] == S153.text_hash(REFERENCE/"sample.json")
    assert sample["model"] == R165.S125.MODEL and sample["system"] == R165.P.SYSTEM
    assert sample["temperature"] == 0.3 and sample["max_tokens"] == R165.P.MAX_OUTPUT
    assert sample["enable_thinking"] is False and sample["response_format"] == "json_object"
    path = out/"inputs/rows.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    order = PROBES + [i for i in sample["ids"] if i not in PROBES]
    config = {k:sample[k] for k in ("model","system","temperature","max_tokens","enable_thinking","response_format")}
    manifest = {"experiment":EXPERIMENT,"ids":order,"probes":PROBES,"instruction":INSTRUCTION,
                "input_rows_sha256_166":source["rows_sha256"],"request_config":config,
                "runner_sha256":S153.text_hash(Path(__file__))}
    S153.freeze_file(out/"sample.json",manifest)
    done = S153.clean_stage(path,order)
    for iid in order:
        src = inputs[iid]
        prompt, ids = render(src,sample["instruction"])
        old_est = S140.m.estimate(src["prompt"])
        new_est = S140.m.estimate(prompt)
        row = {"iid":iid,"prompt":prompt,"prompt_sha256":S162.S146.sha(prompt),
               "166_prompt_sha256":src["prompt_sha256"],
               "keys":{TAGS[int(k)]:v for k,v in src["keys"].items()},
               "candidate_order":ids,"estimated_tokens":src["estimated_tokens"]+new_est-old_est}
        if iid in done:
            assert row == done[iid], iid
        else:
            S140.append(path,row)
    assert len(S153.indexed(path)) == len(order) == S166.N
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":len(order),"rows_sha256":S153.text_hash(path),
                     "sample_sha256":S153.text_hash(out/"sample.json")})
    return manifest


def run(out, plan):
    inputs, f = S162.frozen_stage(out,"inputs",plan["ids"])
    assert f["sample_sha256"] == S153.text_hash(out/"sample.json")
    ref_rows = REFERENCE/"rows.jsonl"
    assert S153.text_hash(ref_rows) == S162.jload(REFERENCE/"summary.json")["rows_sha256"]
    prior = S153.indexed(ref_rows)
    path = out/"rows.jsonl"
    done = S153.clean_stage(path,plan["ids"])
    client = R165.Client(out)

    def evaluate(iid):
        r = inputs[iid]
        assert S162.S146.sha(r["prompt"]) == r["prompt_sha256"]
        try:
            event = client.once(iid,STAGE,r["prompt"],r["estimated_tokens"])
        except RuntimeError:
            event = client.by_pair.get((iid,STAGE))
            if event is None or event["status"] != "http_error":
                raise
        slots, count, failures = decode(event.get("text",""),set(r["candidate_order"]))
        if event["status"] != "ok":
            failures = {"request_error":1}
        targets = set(map(tuple,prior[iid]["window_targets"]))
        old_hits = set(map(tuple,prior[iid]["hits"]))
        hits = targets & {tuple(r["keys"][s]) for s in slots if s is not None}
        item = {
            "iid":iid,"request_id":event["request_id"],"status":event["status"],"http":event.get("http"),
            "declared":count,"slots":slots,"failures":failures,"complete":not failures,
            "copied_first_ten":not failures and slots == r["candidate_order"][:SLOTS],
            "targets":sorted(targets),"hits":sorted(hits),"166_hits":sorted(old_hits),
            "166_retained":sorted(hits & old_hits),
            "prompt_tokens":event.get("prompt_tokens"),"completion_tokens":event.get("completion_tokens"),
            "finish_reason":event.get("finish_reason"),
        }
        item = json.loads(json.dumps(item))
        if iid in done:
            assert item == done[iid], iid
        else:
            S140.append(path,item)
        return item

    try:
        probes = [evaluate(iid) for iid in PROBES]
        old_total = sum(len(r["166_hits"]) for r in probes)
        retained = sum(len(r["166_retained"]) for r in probes)
        assert old_total == 1
        passed = all(r["complete"] for r in probes) and retained == old_total
        S153.freeze_file(out/"gate.json",{
            "probes":PROBES,"delivered":sum(r["complete"] for r in probes),
            "166_hits":old_total,"166_retained":retained,"passed":passed,
        })
        expected = plan["ids"] if passed else PROBES
        for iid in expected[len(PROBES):]:
            evaluate(iid)
        assert set(client.by_pair) == {(i,STAGE) for i in expected}
    finally:
        client.close()
    rows = list(S153.indexed(path).values())
    assert {r["iid"] for r in rows} == set(expected)
    counts = Counter()
    for row in rows:
        counts.update(row["failures"])
    totals = {k:sum(len(r[k]) for r in rows) for k in ("targets","hits","166_hits","166_retained")}
    complete = sum(r["complete"] for r in rows)
    total_ref = S162.jload(REFERENCE/"summary.json")["hits"]
    assert total_ref == 6
    frozen = complete == S166.N and totals["166_retained"] == total_ref
    result = {**totals,"requests":len(rows),"complete":complete,"failures":dict(counts),"gate_passed":passed,
              "copied_first_ten":sum(r["copied_first_ten"] for r in rows),"issue_executions":0,
              "prompt_tokens":sum(r["prompt_tokens"] or 0 for r in rows),
              "completion_tokens":sum(r["completion_tokens"] or 0 for r in rows),
              "status":dict(Counter(r["status"] for r in rows)),"interface_frozen":frozen,
              "rows_sha256":S153.text_hash(path),"requests_sha256":S153.text_hash(out/"requests.jsonl")}
    S153.freeze_file(out/"summary.json",result)
    if frozen:
        S153.freeze_file(out/"interface.json",{
            "encoding":{str(k):v for k,v in TAGS.items()},"instruction":INSTRUCTION,
            "required_distinct_ids":SLOTS,"output_field":"locations",
            "request_config":plan["request_config"],"validated_tasks":complete,"166_hits_retained":total_ref,
            "summary_sha256":S153.text_hash(out/"summary.json"),
        })
    print(json.dumps(result,indent=2),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir",required=True,type=Path)
    args = parser.parse_args()
    S162.memguard.watch()
    plan = prepare(args.outdir)
    run(args.outdir,plan)


if __name__ == "__main__":
    main()
