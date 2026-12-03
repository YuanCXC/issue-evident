"""Freeze compact same-width candidates and compare how their source budget is spent."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import sqlite3
import statistics
import time
import warnings
from collections import Counter
from contextlib import closing
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("s171",ROOT/"scripts/2026-12-03-s3-issue-effect-excerpts.py")
S171=importlib.util.module_from_spec(spec)
spec.loader.exec_module(S171)
S162,S163,S140,S153,S155,S125=S171.S162,S171.S163,S171.S140,S171.S153,S171.S155,S171.S125
ORDINARY,INTERFACE,ARMS=S171.ORDINARY,S171.INTERFACE,S171.ARMS
EXPERIMENT="173-s3-evidence-preserving-expansion"
OLD_SIZE=20
MAX_RANK=40
FORMAT="文件表按位置从 1 编号。每张候选卡依次给出字符串 ID、文件序号、函数限定名、源码。\n"


def compact(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"))


def tag(i):
    assert 1<=i<=MAX_RANK
    return "LOC_"+(chr(64+i) if i<=26 else "A"+chr(64+i-26))


def source_option(text,statements=0):
    return {"text":text,"statements":statements}


def relevant_node(node):
    if not isinstance(node,ast.stmt) or isinstance(node,(*S162.STOP,ast.Pass,ast.Global,ast.Nonlocal)):
        return False
    return not (isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str))


def signature(fn,source):
    if fn is None:
        return source.splitlines()[0] if source else ""
    start=("async " if isinstance(fn,ast.AsyncFunctionDef) else "")+"def "
    suffix=(" -> "+ast.unparse(fn.returns)) if fn.returns is not None else ""
    arguments=ast.unparse(fn.args)
    parameters="[{}]".format(",".join(ast.unparse(p) for p in fn.type_params)) if fn.type_params else ""
    return f"{start}{fn.name}{parameters}({arguments}){suffix}:"


def excerpts(fn,content,key,old_source,meter):
    lo,hi=key[2:]
    lines=content.splitlines()
    raw="\n".join(lines[lo-1:hi])
    sig=signature(fn,raw)
    options=[source_option(sig)]
    with_body=[]
    if fn is not None:
        nodes=[n for n in S171.S147.lexical(fn.body,skip_comprehensions=True) if relevant_node(n)]
        for n in nodes:
            if n.end_lineno-n.lineno>=12:
                continue
            fragment="\n".join(lines[n.lineno-1:n.end_lineno])
            text=fragment if n.lineno==lo else sig+"\n    # ...\n"+fragment
            with_body.append(source_option(text,1))
        stops=sorted({n.end_lineno for n in nodes if n.end_lineno-lo<12})
        for end in stops:
            prefix="\n".join(lines[lo-1:end])
            n=sum(n.end_lineno<=end for n in nodes)
            with_body.append(source_option(prefix,n))
    options.extend(with_body)
    if old_source is not None:
        count=sum(n.end_lineno<lo+len(old_source.splitlines()) for n in nodes) if fn is not None else 0
        options.append(source_option(old_source,count))
    for item in options:
        item["cost"]=meter.count(compact(item["text"]))
    best={}
    for item in options:
        text=item["text"]
        if text not in best or item["statements"]>best[text]["statements"]:
            best[text]=item
    old_menu=sorted(best.values(),key=lambda v:(v["cost"],-v["statements"],v["text"]))
    body_menu=[v for v in old_menu if v["statements"]>0]
    return old_menu,body_menu,sig


def make_card(i,key,rank,source,fn,content,meter):
    original,body,sig=excerpts(fn,content,key,source,meter)
    return {"id":tag(i),"key":list(key),"rank":rank,"old_source":source,"signature":sig,
            "menu":original if source is not None else body}


def render(issue,cards,values,interface):
    files=list(dict.fromkeys(c["key"][0] for c in cards))
    ids={p:i for i,p in enumerate(files,1)}
    refs=[[c["id"],ids[c["key"][0]],c["key"][1],v["text"]] for c,v in zip(cards,values)]
    return interface["instruction"]+FORMAT+compact({"issue":issue,"files":files,"candidates":refs})


def menufloor(cards, arm, meter):
    lists=[]
    for c in cards:
        if arm=="B" and c["old_source"] is not None:
            text=c["old_source"]
            opt=next(o for o in c["menu"] if o["text"]==text)
            lists.append([opt])
        else:
            lists.append(c["menu"])
    return lists


def prompts_fit(issue,cards,interface,meter,cap):
    for arm in ARMS:
        menus=menufloor(cards,arm,meter)
        if meter.prompt(render(issue,cards,[m[0] for m in menus],interface))>cap:
            return False
    return True


def allocate(issue,cards,arm,interface,meter,cap):
    raw_menus=menufloor(cards,arm,meter)
    menus=[]
    for opts in raw_menus:
        # At a token length pick the more completely displayed source option.
        by_cost={}
        for v in opts:
            by_cost.setdefault(v["cost"],v)
        menus.append(list(by_cost.values()))
    variability=[i for i,m in enumerate(menus) if len(m)>1]
    used=[m[0] for m in menus]

    def get(vals):
        p=render(issue,cards,vals,interface)
        return p,meter.prompt(p)

    first,count=get(used)
    assert count<=cap
    if not variability:
        return used,first,count
    points=sorted({v["cost"] for i in variability for v in menus[i]})
    left,right=0,len(points)
    while left<right:
        mid=(left+right)//2
        cut=points[mid]
        trial=[next((v for v in reversed(m) if v["cost"]<=cut),m[0]) for m in menus]
        _,cost=get(trial)
        if cost<=cap:
            used=trial
            left=mid+1
        else:
            right=mid
    _,current=get(used)
    while current<cap:
        moved=False
        for i in sorted(variability,key=lambda j:(used[j]["cost"],j)):
            larger=next((v for v in menus[i] if v["cost"]>used[i]["cost"]),None)
            if larger is None:
                continue
            trial=list(used)
            trial[i]=larger
            _,n=get(trial)
            if n<=cap:
                used,current=trial,n
                moved=True
                break
        if not moved:
            break
    text,count=get(used)
    assert count<=cap
    return used,text,count


def build(ranking,rows,issue,content,interface,meter,cap):
    displayed=S125.present(rows,ranking["iid"])
    pending={(c["path"],c["qname"],c["start"]):c for c in rows}
    parsed={p:S171.find_functions(raw) for p,raw in content.items()}
    slots=[]
    for i,c in enumerate(displayed,1):
        r=pending[(c["path"],c["qname"],c["lines"][0])]
        key=(r["path"],r["qname"],r["start"],r["end"])
        raw=content[key[0]]
        assert "\n".join(raw.splitlines()[key[2]-1:r["use_end"]])==r["src"], (ranking["iid"],key)
        fn=parsed[c["path"]].get(key[2:])
        slots.append(make_card(i,key,None,c["source"],fn,raw,meter))
    assert len(slots)==OLD_SIZE
    assert prompts_fit(issue,slots,interface,meter,cap), (ranking["iid"],cap)
    present={tuple(c["key"][:2]) for c in slots}
    skips=Counter()
    for row in ranking["next"]:
        key=tuple(row["key"])
        if key[:2] in present:
            skips["same_identity"]+=1
            continue
        path=key[0]
        fn=parsed[path].get(key[2:])
        card=make_card(len(slots)+1,key,row["rank"],None,fn,content[path],meter)
        if not card["menu"]:
            skips["no_complete_statement"]+=1
            continue
        if not prompts_fit(issue,[*slots,card],interface,meter,cap):
            skips["budget"]+=1
            continue
        slots.append(card)
        present.add(key[:2])
    choices,text,tokens={},{},{}
    for arm in ARMS:
        choices[arm],text[arm],tokens[arm]=allocate(issue,slots,arm,interface,meter,cap)
    assert [v["text"] for v in choices["B"][:OLD_SIZE]]==[c["source"] for c in displayed]
    for arm in ARMS:
        assert all(v["statements"]>0 for v in choices[arm][OLD_SIZE:])
    keys={c["id"]:c["key"][:2] for c in slots}
    width=len(slots)
    raw=[{k:v for k,v in c.items() if k!="menu"} for c in slots]
    return {"iid":ranking["iid"],"snapshot_id":ranking["snapshot_id"],"window_order_sha256":ranking["window_order_sha256"],
            "rank_verified":ranking["verified"],"candidate_order":list(keys),"keys":keys,"cards":raw,"options":choices,
            "prompt_tokens":tokens,"prompts":text,"changed":text["A"]!=text["B"],"width":width,"skips":dict(skips),
            "old_preserved":{a:sum(v["text"]==c["old_source"] for v,c in zip(choices[a][:OLD_SIZE],slots)) for a in ARMS}}


def prepare(out,tokenizer):
    ids=S162.jload(out/"cohort.json")["ids"]
    ranked,rf=S162.frozen_stage(out,"ranking",ids)
    old,window=S162.frozen_stage(S163.OFFLINE,"inputs",ids)
    reference={r["iid"]:r["cand"]["B"] for r in S153.jsonl(ORDINARY)}
    requests={r["iid"]:r for r in S153.jsonl(S162.REF125/"requests.jsonl") if r["stage"]=="B" and r["status"]=="ok"}
    assert set(ids)==set(reference)==set(requests)
    iface=S162.jload(INTERFACE)
    config=iface["request_config"]
    assert iface["summary_sha256"]==S153.text_hash(INTERFACE.with_name("summary.json"))
    assert config=={"model":S125.MODEL,"system":S171.R165.P.SYSTEM,"temperature":0.3,
                    "max_tokens":S171.R165.P.MAX_OUTPUT,"enable_thinking":False,"response_format":"json_object"}
    meter=S171.Meter(tokenizer,config["system"])
    path=out/"preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    plan={"ids":ids,"experiment":EXPERIMENT,"request_config":config,"interface_sha256":S153.text_hash(INTERFACE),
          "ranking_sha256":rf["rows_sha256"],"window_sha256":window["rows_sha256"],
          "budget_requests_sha256":S153.text_hash(S162.REF125/"requests.jsonl"),"runner_sha256":S153.text_hash(Path(__file__))}
    S153.freeze_file(out/"sample.json",plan)
    done=S153.clean_stage(path,ids)
    started=time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB,uri=True)) as db:
        for n,iid in enumerate(ids,1):
            destination=S163.artifact(out,"preflight",iid)
            if iid in done:
                assert S155.digest(destination)==done[iid]["packet_sha256"]
                continue
            assert S155.digest(S162.serial_file(S163.OFFLINE,iid))==old[iid]["packet_sha256"]
            source=S162.load_packet(S163.OFFLINE,iid)
            like=ranked[iid]
            assert like["snapshot_id"]==source["snapshot_id"] and like["window_order_sha256"]==source["window_order_sha256"]
            history=requests[iid]
            raw=S125.build_prompt(source["issue"],S125.present(reference[iid],iid))
            assert S162.S146.sha(raw)==history["prompt_sha256"] and meter.prompt(raw)==history["prompt_tokens"],iid
            old_total=history["prompt_tokens"]+history["completion_tokens"]
            cap=old_total-config["max_tokens"]
            files=list(dict.fromkeys([*(r["path"] for r in reference[iid]),*(r["key"][0] for r in like["next"])]))
            text=S163.sources_for(db,source["snapshot_id"],files)
            packet=build(like,reference[iid],source["issue"],text,iface,meter,cap)
            sha=S163.write_packet(destination,packet)
            S140.append(path,{"iid":iid,"packet_sha256":sha,"width":packet["width"],"tokens":packet["prompt_tokens"],
                              "old_preserved":packet["old_preserved"],"old_total":old_total,"input_cap":cap,
                              "changed":packet["changed"],"skips":packet["skips"],"rank_verified":packet["rank_verified"]})
            S153.progress("pack",n,len(ids),iid,started)
    rows=S153.indexed(path)
    assert set(rows)==set(ids)
    widths=[r["width"] for r in rows.values()]
    stats={"tasks":len(rows),"rows_sha256":S153.text_hash(path),"sample_sha256":S153.text_hash(out/"sample.json"),
           "width_min":min(widths),"width_median":statistics.median(widths),"width_max":max(widths),
           "expanded_tasks":sum(w>OLD_SIZE for w in widths),"added_candidates":sum(w-OLD_SIZE for w in widths),
           "rank_verified":sum(r["rank_verified"] for r in rows.values()),"125_total":sum(r["old_total"] for r in rows.values()),
           "old_preserved":{a:sum(r["old_preserved"][a] for r in rows.values()) for a in ARMS},
           "max_pair_delta":max(abs(r["tokens"]["A"]-r["tokens"]["B"]) for r in rows.values()),
           "median_pair_delta":statistics.median(abs(r["tokens"]["A"]-r["tokens"]["B"]) for r in rows.values()),
           "prompt_tokens":{a:sum(r["tokens"][a] for r in rows.values()) for a in ARMS},
           "unused_budget":{a:sum(r["input_cap"]-r["tokens"][a] for r in rows.values()) for a in ARMS},
           "skip_reasons":dict(sum((Counter(r["skips"]) for r in rows.values()),Counter()))}
    S153.freeze_file(path.with_name("freeze.json"),stats)
    print(json.dumps(stats,indent=2),flush=True)


def score(out):
    ids=S162.jload(out/"sample.json")["ids"]
    packs,f=S162.frozen_stage(out,"preflight",ids)
    gold=S162.R159.frozen_gold(S162.REF159)
    replay,rf=S162.frozen_stage(S162.REF159,"replay",ids)
    old=S153.indexed(S162.REF125/"rows.jsonl")
    gold_hash=S153.text_hash(S162.REF159/"gold/rows.jsonl")
    assert set(ids)==set(gold)==set(old) and rf["gold_sha256"]==gold_hash
    path=out/"score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        artifact=S163.artifact(out,"preflight",iid)
        assert S155.digest(artifact)==packs[iid]["packet_sha256"]
        p=S163.load_packet(artifact)
        r=replay[iid]
        assert (p["snapshot_id"],p["window_order_sha256"])==(r["snapshot_id"],r["window_order_sha256"])
        targets=set(map(tuple,r["new_targets_window"]))
        assert targets<=set(map(tuple,gold[iid]["targets"]))
        original={tuple(c["key"][:2]) for c in p["cards"][:OLD_SIZE]}
        historical=old[iid]["arms"]["B"]
        assert original==set(map(tuple,historical["cand"]))
        new={tuple(c["key"][:2]) for c in p["cards"][OLD_SIZE:]}
        additions=new&targets
        row={"iid":iid,"targets":sorted(targets),"125_B_hits":sorted(targets&set(map(tuple,historical["final"][:10]))),
             "candidate_targets":sorted(targets & (original|new)),"old_candidate_targets":sorted(targets&original),
             "new_evidence_targets":sorted(additions),"changed":bool(p["changed"]),"width":p["width"],
             "admitted_ranks":[{"rank":c["rank"],"key":c["key"][:2]} for c in p["cards"][OLD_SIZE:]]}
        row=json.loads(json.dumps(row))
        if iid in done:
            assert row==done[iid],iid
        else:
            S140.append(path,row)
    rows=list(S153.indexed(path).values())
    outstats={k:sum(len(r[k]) for r in rows) for k in
              ("targets","125_B_hits","candidate_targets","old_candidate_targets","new_evidence_targets")}
    outstats.update(tasks=len(rows),rows_sha256=S153.text_hash(path),preflight_rows_sha256=f["rows_sha256"],
                    gold_sha256=gold_hash,model_requests=0,issue_executions=0,
                    new_evidence_tasks=sum(bool(r["new_evidence_targets"]) for r in rows))
    outstats["gate_passed"]=f["old_preserved"]["B"]==OLD_SIZE*len(rows) and outstats["new_evidence_targets"]>0
    S153.freeze_file(path.with_name("freeze.json"),outstats)
    print(json.dumps(outstats,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    p.add_argument("--tokenizer",required=True,type=Path)
    args=p.parse_args()
    warnings.filterwarnings("ignore",category=SyntaxWarning)
    S162.memguard.watch()
    prepare(args.outdir,args.tokenizer)
    score(args.outdir)


if __name__=="__main__":
    main()
