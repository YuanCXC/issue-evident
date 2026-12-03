"""Rebuild the original 125 B rank prefix without loading evaluation labels."""
from __future__ import annotations

import argparse
import importlib.util
import json
import time
import warnings
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("s172",ROOT/"scripts/2026-12-03-s3-argument-contrast.py")
S172=importlib.util.module_from_spec(spec)
spec.loader.exec_module(S172)
S162,S163,S140,S153,S155,S125=S172.S162,S172.S163,S172.S140,S172.S153,S172.S155,S172.S125
ORDINARY=S172.ORDINARY
EXPERIMENT="173-s3-evidence-preserving-expansion"


def prepare(out):
    ids=S162.jload(S163.OFFLINE/"sample.json")["ids"]
    original,freeze=S162.frozen_stage(S163.OFFLINE,"inputs",ids)
    candidates={r["iid"]:r["cand"]["B"] for r in S153.jsonl(ORDINARY)}
    assert set(candidates)==set(ids)
    path=out/"ranking/rows.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    S153.freeze_file(out/"cohort.json",{"ids":ids,"experiment":EXPERIMENT,
                     "window_rows_sha256":freeze["rows_sha256"],
                     "candidates_sha256":S153.text_hash(ORDINARY),"ranking_runner_sha256":S153.text_hash(Path(__file__))})
    done=S153.clean_stage(path,ids)
    start=time.monotonic()
    for n,iid in enumerate(ids,1):
        if iid in done:
            continue
        assert S155.digest(S162.serial_file(S163.OFFLINE,iid))==original[iid]["packet_sha256"]
        packet=S162.load_packet(S163.OFFLINE,iid)
        original20=[S172.key_from_row(c) for c in candidates[iid]]
        ranks=S172.ranked_window(iid,set(packet["files"]),packet["issue"],original20)
        if ranks is not None:
            next_rows=[{"rank":i,"key":k} for k,i in sorted(ranks.items(),key=lambda x:x[1]) if 21<=i<=40]
        else:
            next_rows=[]
        S140.append(path,{"iid":iid,"snapshot_id":packet["snapshot_id"],"window_order_sha256":packet["window_order_sha256"],
                          "verified":ranks is not None,"original20":original20,"next":next_rows})
        S153.progress("ranks",n,len(ids),iid,start)
    rows=S153.indexed(path)
    assert set(rows)==set(ids)
    summary={"tasks":len(rows),"rows_sha256":S153.text_hash(path),
             "verified":sum(r["verified"] for r in rows.values()),"new_rank_rows":sum(len(r["next"]) for r in rows.values())}
    S153.freeze_file(path.with_name("freeze.json"),summary)
    print(json.dumps(summary,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    warnings.filterwarnings("ignore",category=SyntaxWarning)
    S162.memguard.watch(S125.RSS_LIMIT)
    prepare(args.outdir)


if __name__=="__main__":
    main()
