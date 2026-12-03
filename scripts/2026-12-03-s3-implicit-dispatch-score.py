"""Freeze blind dispatch judgments before opening the historical score data."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s169", ROOT / "scripts/2026-12-03-s3-implicit-dispatch.py")
S169 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S169)
S162, S140, S153 = S169.S162, S169.S140, S169.S153


def freeze_review(out, rows, frozen):
    path = out / "review/judgments.json"
    judgments = S162.jload(path)
    reviewed = {}
    for r in judgments["binding_reviews"]:
        pair = (r["iid"], r["binding"])
        assert pair not in reviewed and 1 <= r["binding"] <= len(rows[r["iid"]]["bindings"])
        b = rows[r["iid"]]["bindings"][r["binding"] - 1]
        assert r["issue_quote"] == b["issue_quote"]
        assert r["verdict"] in {"confirmed", "misbound", "unknown"}
        reviewed[pair] = r
    assert len(reviewed) == sum(len(r["bindings"]) for r in rows.values())
    freeze = {"bindings_rows_sha256": frozen["rows_sha256"], "judgments_sha256": S153.text_hash(path),
              "reviewed": len(reviewed), "misbindings": sum(r["verdict"]=="misbound" for r in reviewed.values())}
    S153.freeze_file(path.with_name("freeze.json"),freeze)
    return reviewed,freeze


def score(out):
    ids = S162.jload(out/"sample.json")["ids"]
    rows, frozen = S162.frozen_stage(out,"bindings",ids)
    reviews, review_freeze = freeze_review(out, rows, frozen)

    gold=S162.R159.frozen_gold(S162.REF159)
    replay,rf=S162.frozen_stage(S162.REF159,"replay",ids)
    old=S153.indexed(S162.REF125/"rows.jsonl")
    gold_hash=S153.text_hash(S162.REF159/"gold/rows.jsonl")
    assert set(gold)==set(old)==set(ids) and rf["gold_sha256"]==gold_hash
    path=out/"score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        r, g = rows[iid], replay[iid]
        assert (r["snapshot_id"], r["window_order_sha256"]) == (g["snapshot_id"], g["window_order_sha256"])
        targets = set(map(tuple,g["new_targets_window"]))
        assert targets <= set(map(tuple,gold[iid]["targets"]))
        prior = targets & set(map(tuple,old[iid]["arms"]["B"]["final"][:10]))
        a = set(map(tuple,r["A_reachable"]))
        extra, relevant, direct = set(), set(), set()
        confirmed = 0
        for n,b in enumerate(r["bindings"],1):
            judgment = reviews[iid,n]
            if judgment["verdict"] != "confirmed":
                continue
            confirmed += 1
            b_set = set(map(tuple,b["B_added"])) - a
            extra.update(b_set)
            if judgment["issue_relevant"] and not b["issue_names_target"]:
                relevant.update(b_set)
                k = tuple(b["target_key"])
                if k in b_set:
                    direct.add(k)
        item = {"iid":iid,"dev":r["dev"],"attempted":bool(r["attempts"]),"confirmed":confirmed,
                "targets":len(targets),"A_targets":sorted(a&targets),"B_added_functions":sorted(extra),
                "B_added_targets":sorted(extra&targets),"B_added_125_missed":sorted((extra&targets)-prior),
                "issue_bound_unnamed_targets":sorted(relevant&targets),
                "issue_bound_unnamed_direct_targets":sorted(direct&targets),
                "issue_bound_unnamed_125_missed":sorted((relevant&targets)-prior)}
        item=json.loads(json.dumps(item))
        if iid in done:
            assert done[iid]==item
        else:
            S140.append(path,item)
    all_rows=S153.indexed(path)
    result={"tasks":len(ids),"reviewed":review_freeze["reviewed"],"misbindings":review_freeze["misbindings"],
            "model_requests":0,"issue_executions":0}
    for label, dev in (("development",True),("remaining",False)):
        subset=[r for r in all_rows.values() if r["dev"]==dev]
        result[label]={"tasks":len(subset),"attempted_tasks":sum(r["attempted"] for r in subset),
                       "bound_tasks":sum(bool(r["confirmed"]) for r in subset),
                       **{k:sum(len(r[k]) for r in subset) for k in
                          ("B_added_functions","B_added_targets","B_added_125_missed",
                           "issue_bound_unnamed_targets","issue_bound_unnamed_direct_targets")}}
    result["model_gate_met"]=result["remaining"]["issue_bound_unnamed_targets"]>0
    S153.freeze_file(path.with_name("freeze.json"),{**result,"rows_sha256":S153.text_hash(path),
                     "gold_sha256":gold_hash,"review_sha256":S153.text_hash(out/"review/freeze.json")})
    print(json.dumps(result,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    score(args.outdir)


if __name__=="__main__":
    main()
