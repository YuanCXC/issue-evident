"""Run the validated terminal interface on a frozen evidence-query arm."""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import statistics
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "checks200", ROOT / "scripts/2026-12-07-s3-evidence-queries.py"
)
E = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(E)
X, P, R189, S125 = E.X, E.P, E.R189, E.S125
T = E.load("terminal199", "2026-12-07-s3-grounded-plan-terminal.py")
G = E.load("seeded201", "2026-12-07-s3-evidence-seeded-plans.py")
REFERENCE = E.BASE / "terminal-ids"
SEED, SIZE = 20261207200, 12


def materials(out):
    manifest = P.read_json(out / "manifest.json")
    if manifest["experiment"] == G.EXP:
        G.checked(out)
    else:
        E.checked(out)
    rows = X.frozen_rows(out, "execution")
    sources = R189.read_jsonl(P.SOURCE / "rows.jsonl")
    interface = P.read_json(T.INTERFACE)
    assert interface["request_config"]["model"] == S125.MODEL == "Qwen/Qwen3-8B"
    assert interface["request_config"]["system"] == S125.SYSTEM
    assert len(rows) == len(manifest["ids"]) == 299
    return manifest["ids"], rows, sources, interface


def reference_outputs():
    freeze = T.load_freeze(REFERENCE)
    rows = {}
    for phase in ("pilot", "main"):
        part = X.frozen_rows(REFERENCE / phase, "final")
        assert not (rows.keys() & part.keys())
        events = R189.read_jsonl(REFERENCE / phase / "requests.jsonl", "request_id")
        for iid, row in part.items():
            event = events[row["request_id"]]
            assert event["iid"] == iid and event["status"] == row["status"] == "ok"
            assert event["prompt_sha256"] == freeze["budget"][iid]["sha256"]
        rows.update(part)
    assert rows.keys() == freeze["budget"].keys()
    return freeze, rows


def render(iid, arm, execution, sources, interface):
    case = P.source_case(iid, sources)
    row = execution[iid]
    case["library"].extend(row["extra"])
    return T.render(iid, case, row["tables"][arm], interface)


def prepare(out, dest, arm):
    ids, rows, sources, interface = materials(out)
    prior, _ = reference_outputs()
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S125.SYSTEM)
    cap = interface["request_config"]["max_tokens"]
    inputs = {}
    for iid in ids:
        text, eligible = render(iid, arm, rows, sources, interface)
        sha256 = R189.digest(text)
        inputs[iid] = {"tokens": meter.prompt(text), "sha256": sha256, "width": len(eligible),
                       "reused": sha256 == prior["budget"][iid]["sha256"]}
    counts = [r["tokens"] for r in inputs.values()]
    assert max(counts) < 22000
    changed = [iid for iid in ids if not inputs[iid]["reused"]]
    freeze = {"ids": ids, "arm": arm, "model": S125.MODEL,
              "pilot_ids": sorted(random.Random(SEED).sample(changed, min(SIZE,len(changed)))),
              "changed_ids": changed, "inputs": inputs,
              "output_cap": cap, "prompt_median": statistics.median(counts), "prompt_max": max(counts),
              "reserve_total": sum(counts)+len(counts)*cap,
              "reserve_new": sum(inputs[iid]["tokens"]+cap for iid in changed),
              "reused_prompts": len(ids)-len(changed),
              "execution_sha256": P.file_hash(out/"execution.jsonl"),
              "reference_sha256": P.file_hash(REFERENCE/"input-freeze.json"),
              "interface_sha256": P.file_hash(T.INTERFACE),
              "runner_sha256": P.file_hash(Path(__file__))}
    R189.freeze_json(dest/"input-freeze.json",freeze)
    print(json.dumps({k:v for k,v in freeze.items() if k not in ("ids","inputs","changed_ids")},indent=2),flush=True)


def checked(out, dest, arm):
    freeze = P.read_json(dest/"input-freeze.json")
    assert freeze["model"] == S125.MODEL and freeze["arm"] == arm
    assert freeze["execution_sha256"] == P.file_hash(out/"execution.jsonl")
    assert freeze["reference_sha256"] == P.file_hash(REFERENCE/"input-freeze.json")
    assert freeze["interface_sha256"] == P.file_hash(T.INTERFACE)
    assert freeze["runner_sha256"] == P.file_hash(Path(__file__))
    return freeze


def run(out, dest, arm, pilot):
    _, rows, sources, interface = materials(out)
    freeze = checked(out,dest,arm)
    pilots = freeze["pilot_ids"]
    if pilot:
        selected = pilots
        directory = dest/"pilot"
    else:
        checked_pilots = X.frozen_rows(dest/"pilot","final")
        assert checked_pilots.keys() == set(pilots)
        assert sum(r["valid"]==10 and r["status"]=="ok" for r in checked_pilots.values()) >= min(10,len(pilots))
        selected = [iid for iid in freeze["changed_ids"] if iid not in pilots]
        directory = dest/"main"
    directory.mkdir(parents=True,exist_ok=True)
    cap = freeze["output_cap"]
    reserve = sum(freeze["inputs"][iid]["tokens"]+cap for iid in selected)

    def evaluate(client, iid):
        text, eligible = render(iid, arm, rows, sources, interface)
        record = freeze["inputs"][iid]
        assert R189.digest(text)==record["sha256"] and len(eligible)==record["width"]
        event = client.once(iid,"final",text,record["tokens"])
        chosen,n,errors = R189.S168.decode(event.get("text",""),set(eligible))
        return {"iid":iid,"locations":[eligible.get(key) for key in chosen],
                "returned":n,"valid":sum(key is not None for key in chosen),"errors":errors,
                "request_id":event["request_id"],"status":event["status"],
                "tokens":(event.get("prompt_tokens") or 0)+(event.get("completion_tokens") or 0)}

    if selected:
        P.generate(directory,"final",cap,reserve*11//10,selected,evaluate)
    else:
        (directory/"final.jsonl").touch()
        R189.freeze_json(directory/"final-freeze.json",{"tasks":0,"rows_sha256":P.file_hash(directory/"final.jsonl")})
    if pilot:
        outputs = X.frozen_rows(directory,"final")
        print(json.dumps({"pilot":len(outputs),"complete":sum(r["valid"]==10 for r in outputs.values())}),flush=True)


def score(out,dest,arm):
    freeze = checked(out,dest,arm)
    pilot,main = (X.frozen_rows(dest/stage,"final") for stage in ("pilot","main"))
    assert not (pilot.keys() & main.keys())
    sent = pilot | main
    assert sent.keys() == set(freeze["changed_ids"])
    prior_inputs, prior_outputs = reference_outputs()
    reused = {iid: prior_outputs[iid] for iid in freeze["ids"] if freeze["inputs"][iid]["reused"]}
    for iid in reused:
        assert freeze["inputs"][iid]["sha256"] == prior_inputs["budget"][iid]["sha256"]
    rows = sent | reused
    gold = R189.read_jsonl(R189.SOURCES["gold"])
    previous = P.read_json(E.BASE/"terminal-ids/summary.json")
    previous = {row["iid"]:row for row in previous["cases"]}
    if arm.startswith("old_"):
        plans = X.frozen_rows(E.BASE,"plan")
    elif P.read_json(out/"manifest.json")["experiment"] == G.EXP:
        plans = X.frozen_rows(out/"sample","plan") | X.frozen_rows(out/"remaining","plan")
    else:
        plans = X.frozen_rows(out,"plan")
    assert set(freeze["ids"])==rows.keys()==gold.keys()==previous.keys()==plans.keys()
    counts = Counter()
    details = []
    for iid, row in sorted(rows.items()):
        truth = set(map(tuple,gold[iid]["targets"]))
        hit = truth & {tuple(value) for value in row["locations"] if value is not None}
        ref = set(map(tuple,previous[iid]["hits"]))
        rule = set(map(tuple,previous[iid]["rules"]))
        counts.update(gold=len(truth),hits=len(hit),prior=len(ref),rules=len(rule),
                      new_vs_prior=len(hit-ref),lost_vs_prior=len(ref-hit),
                      better=len(hit)>len(ref),worse=len(hit)<len(ref),
                      complete=row["valid"]==10,valid_slots=row["valid"],
                      final_tokens=row["tokens"],non_ok=row["status"]!="ok")
        details.append({"iid":iid,"hits":sorted(hit),"prior":sorted(ref),"rules":sorted(rule)})
    assert (counts["gold"],counts["prior"],counts["rules"])==(321,201,169)
    meta=dict(counts)|{"tasks":len(rows),"arm":arm,"model":S125.MODEL,
                       "plan_tokens":sum(r["tokens"] for r in plans.values()),
                       "relative_gain_vs_rules":counts["hits"]/169-1,
                       "recall_at_10":counts["hits"]/321,"pilot_reused":len(pilot),
                       "reference_reused":len(reused),"new_requests":len(sent),
                       "new_request_tokens":sum(r["tokens"] for r in sent.values()),
                       "max_terminal_functions":26,"full_calls_per_task":3,"issue_executions":0}
    R189.freeze_json(dest/"summary.json",{"summary":meta,"cases":details})
    print(json.dumps(meta,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("prepare","pilot","run","score"))
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--arm",choices=E.ARMS,default="new_evidence")
    args=parser.parse_args()
    T.F.memguard.watch(X.RAM_MIB)
    dest = args.out/("terminal-"+args.arm)
    if args.stage=="prepare":
        prepare(args.out,dest,args.arm)
    elif args.stage in ("pilot","run"):
        run(args.out,dest,args.arm,args.stage=="pilot")
    else:
        score(args.out,dest,args.arm)


if __name__=="__main__":
    main()
