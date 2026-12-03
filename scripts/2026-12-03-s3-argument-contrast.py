"""Freeze equal-size 125-tail variants using verified argument contrasts."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import sqlite3
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from itertools import combinations
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s169",ROOT/"scripts/2026-12-03-s3-implicit-dispatch.py")
S169=importlib.util.module_from_spec(spec)
spec.loader.exec_module(S169)
S165,S163,S162,S140,S153,S155=S169.S165,S169.S163,S169.S162,S169.S140,S169.S153,S169.S155
S147,S156,S157=S165.S147,S165.S156,S165.S157
S125=S165.load("s125","2026-11-26-s3-multiquery-rerank.py")
ORDINARY=S162.REF125.parent/"20261126-candidates/candidates.jsonl"
OLD_BUDGETS=ORDINARY.with_name("precheck.json")
INTERFACE=S162.RUNS/"168-s3-string-ids/20261203T143256-pilot/interface.json"
EXPERIMENT="172-s3-argument-contrast"
ANCHORS=10
TAIL=19
ARMS=("A","B")
MISSING=object()


def json_text(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"))


def closed_literal(node):
    if node is None:
        return MISSING
    try:
        value=ast.literal_eval(node)
    except (TypeError,ValueError,RecursionError):
        return MISSING
    if type(value) not in (type(None),bool,int,float,str,bytes,tuple,list,dict,set):
        return MISSING
    return [type(value).__name__,ast.unparse(node),repr(value)]


def strip_value(value):
    if not isinstance(value,ast.AST):
        return None
    return ast.unparse(value)


def arguments(fn,call,receiver):
    if any(isinstance(a,ast.Starred) for a in call.args) or any(a.arg is None for a in call.keywords):
        return None
    sig=S157.signature(fn)
    try:
        args=sig.bind(*([None] if receiver else []),*call.args,**{k.arg:k.value for k in call.keywords})
    except TypeError:
        return None
    actual=set(args.arguments)
    args.apply_defaults()
    out={}
    for name,value in args.arguments.items():
        if isinstance(value,ast.AST):
            parsed=closed_literal(value)
            out[name]={"source":strip_value(value),"origin":"actual" if name in actual else "default",
                       "literal":None if parsed is MISSING else parsed}
        elif value is None and receiver:
            out[name]={"source":receiver,"origin":"receiver","literal":None}
    return out


def location(path,lines,start,end):
    return {"path":path,"lines":[start,end],"source":"\n".join(lines[start-1:end])}


def used_parameters(fn,path,lines):
    formals=set(S157.signature(fn).parameters)
    found={}
    nodes=list(S147.lexical(fn.body,skip_comprehensions=True))
    parents={child:n for n in nodes if not isinstance(n,(*S162.STOP,*S147.SCOPES)) for child in ast.iter_child_nodes(n)}
    written=defaultdict(list)
    for n in nodes:
        if isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)) and n.id in formals:
            written[n.id].append(n.lineno)
    loads=sorted((n for n in nodes if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id in formals),
                 key=lambda n:(n.lineno,n.col_offset))
    for n in loads:
        if n.id in found or (written[n.id] and min(written[n.id])<=n.lineno):
            continue
        root=n
        while root in parents and not isinstance(root,ast.stmt):
            root=parents[root]
        if not isinstance(root,ast.stmt):
            continue
        if isinstance(root,(ast.If,ast.While)) and any(child is n for child in ast.walk(root.test)):
            end=root.test.end_lineno
            kind="condition"
        else:
            end=root.end_lineno
            kind=type(root).__name__
        found[n.id]={**location(path,lines,root.lineno,end),"read_line":n.lineno,"kind":kind}
    return found


def key_from_row(c):
    return c["path"],c["qname"],c["start"],c["end"]


def key_from_member(m):
    return *m["key"],*m["span"]


def compile_graph(packet,sources,anchors):
    idx=S169.Index(packet,sources)
    idx.demo=False
    by_key={key_from_member(m):int(mid) for mid,m in packet["members"].items() if int(mid) in idx.nodes}
    anchor_positions={by_key[k]:i for i,k in enumerate(anchors,1) if k in by_key and idx.nodes[by_key[k]] is not None}
    owners={}
    for path,tree in idx.trees.items():
        if tree is not None:
            for cls in tree.body:
                if isinstance(cls,ast.ClassDef) and not cls.decorator_list and not cls.keywords:
                    owners.update({(path,n):(path,cls) for n in cls.body if isinstance(n,S162.FUNCTIONS)})
    calls=defaultdict(list)
    unknown=Counter()
    uses={}
    try:
        for mid,rank in anchor_positions.items():
            caller=idx.nodes[mid]
            p=idx.keys[mid][0]
            assigned=S147.bindings(caller.body)
            locals_=set(assigned)|set(S157.signature(caller).parameters)
            first=(caller.args.posonlyargs+caller.args.args)
            receiver_name=first[0].arg if first and not caller.decorator_list else None
            owner=owners.get((p,caller))
            for call,guards in S165.lexical_calls(caller.body):
                symbol=S156.name(call.func)
                if not symbol:
                    unknown["dynamic_symbol"]+=1
                    continue
                receiver, dot, method=symbol.partition(".")
                target_id=idx.calls.resolve(p,symbol,locals_)
                mode="ordinary_direct"
                bound_receiver=None
                if target_id is None and dot and "." not in method:
                    cls=None
                    if receiver==receiver_name and receiver not in assigned and owner:
                        cls=owner
                        mode="declared_receiver"
                    elif len(assigned.get(receiver,()))==1:
                        for stmt in caller.body:
                            name,value=S156.assignment(stmt)
                            if name==receiver and stmt.end_lineno<call.lineno and isinstance(value,ast.Call):
                                entity=idx.entity(p,S156.name(value.func) or "")
                                if entity and isinstance(entity[1],ast.ClassDef) and idx.class_value(entity,()):
                                    cls=entity
                                    mode="concrete_receiver"
                                break
                    if cls:
                        status,node,_=idx.lookup(cls,method)
                        if status=="method":
                            target_id=idx.mid(node)
                            bound_receiver=receiver
                if target_id is None or idx.nodes.get(target_id) is None:
                    unknown["unbound_target"]+=1
                    continue
                fn=idx.nodes[target_id]
                actual=arguments(fn,call,bound_receiver)
                if actual is None:
                    unknown["unbound_arguments"]+=1
                    continue
                if target_id not in uses:
                    path=idx.keys[target_id][0]
                    uses[target_id]=used_parameters(fn,path,idx.lines[path])
                sites={**location(p,idx.lines[p],call.lineno,call.end_lineno),"column":call.col_offset,
                       "caller":idx.keys[mid],"caller_position":rank,"arguments":actual,
                       "target_mode":mode,"guards":guards,"call_expression":ast.unparse(call)}
                calls[target_id].append(sites)
        output=[]
        for mid,sites in calls.items():
            sites.sort(key=lambda r:(r["caller_position"],r["lines"],r["column"]))
            pairs=[]
            for field,read in uses[mid].items():
                states=[(i,row["arguments"][field]["literal"]) for i,row in enumerate(sites)
                        if field in row["arguments"] and row["arguments"][field]["literal"] is not None]
                for (a,x),(b,y) in combinations(states,2):
                    if (x[0],x[2])==(y[0],y[2]):
                        continue
                    pairs.append({"parameter":field,"sites":[a,b],"strategies":[x[1],y[1]],"use":read})
            key=key_from_member(packet["members"][str(mid)])
            path=key[0]
            fn=idx.nodes[mid]
            output.append({"member":list(key),"head":location(path,idx.lines[path],key[2],min(key[3],key[2]+11)),
                           "signature":f"{fn.name}({ast.unparse(fn.args)})",
                           "calls":sites,"uses":uses[mid],"pairs":pairs})
        output.sort(key=lambda r:(r["member"][0],r["member"][2],r["member"][1]))
        return output,dict(unknown),len(anchor_positions)
    finally:
        idx.close()


def ranked_window(iid,files,issue,original):
    world=None
    try:
        world=S125.P1.P1World(iid,query_mode="single")
        terms=S125.P0.tokenize_text(issue)
        world.build(terms,q_text=issue)
        pool=world._p0
        meta,cnts,index=pool.fn_index
        scores=index.score_query(terms)
        order=sorted(range(len(meta)),key=lambda i:(-scores[i],meta[i]["path"],meta[i]["qname"]))
        fusion,_=pool._multi_order(meta,cnts,order,issue)
        window=[key_from_row(meta[i]) for i in fusion if meta[i]["path"] in files and not S125.P0._is_test_path(meta[i]["path"])]
        if window[:len(original)]!=original:
            return None
        return {k:r for r,k in enumerate(window,1)}
    finally:
        if world is not None:
            world.close()
        del world
        gc.collect()


def candidate(row):
    return {"key":list(key_from_row(row)),"lines":[row["start"],row["use_end"]],"source":row["src"]}


def proof_cost(proof):
    return sum(len(v["source"]) for v in proof["points"])


def evidence(r):
    calls=r["calls"]
    if r["pairs"]:
        def render(pair):
            a,b=(calls[i] for i in pair["sites"])
            field=pair["parameter"]
            return {"parameter":field,"strict_contrast":True,"signature":r["signature"],
                    "arguments":[a["arguments"][field],b["arguments"][field]],
                    "points":[*(dict((k,c[k]) for k in ("path","lines","source")) for c in (a,b)),pair["use"]]}
        return min(map(render,r["pairs"]),key=proof_cost)
    sites=calls[:2]
    field=next((k for k in r["uses"] if all(k in c["arguments"] for c in sites)),None)
    if field is None:
        return None
    return {"parameter":field,"strict_contrast":False,"signature":r["signature"],
            "arguments":[s["arguments"][field] for s in sites],
            "points":[*(dict((k,c[k]) for k in ("path","lines","source")) for c in sites),r["uses"][field]]}


def tail(record):
    return {"key":record["member"],"lines":record["head"]["lines"],"source":record["head"]["source"],
            "proof":evidence(record)}


def prompt(issue,cards,iface):
    flat=[]
    for i,c in enumerate(cards,1):
        row={"id":iface["encoding"][str(i)],"path":c["key"][0],"qname":c["key"][1],"lines":c["lines"],"source":c["source"]}
        if c.get("proof") is not None:
            row["call_evidence"]=c["proof"]
        flat.append(row)
    return iface["instruction"]+json_text({"issue":issue,"candidates":flat})


def estimate(issue,cards,iface):
    return S125.m.estimate(prompt(issue,cards,iface))


def fit(issue,base,replacements,cap,iface):
    common=[dict(c) for c in base[:-1]]
    close={a:dict(replacements[a]) for a in ARMS}

    def build():
        boards={a:[*common,close[a]] for a in ARMS}
        return boards,{a:estimate(issue,boards[a],iface) for a in ARMS}

    while True:
        boards,tokens=build()
        if max(tokens.values())<=cap:
            return boards,tokens
        # Remove the same common preview line in both arms before resorting to
        # dropping an entire evidence bundle. The candidate slots stay fixed.
        options=[c for c in common if c["source"] and len(c["source"].splitlines())>2]
        if options:
            c=max(options,key=lambda x:len(x["source"]))
            source=c["source"].splitlines()[:-1]
            c["source"]="\n".join(source)
            c["lines"]=[c["lines"][0],c["lines"][0]+len(source)-1]
        elif any(c.get("proof") for c in close.values()):
            for c in close.values():
                c.pop("proof",None)
            common=[dict(c) for c in base[:-1]]
        else:
            raise ValueError("The shared candidate directory exceeds the original estimated cap")


def executable_spans(fn):
    if fn is None:
        return []
    spans=[]
    for n in S147.lexical(fn.body,skip_comprehensions=True):
        if isinstance(n,ast.stmt) and not isinstance(n,(*S162.STOP,ast.Pass,ast.Global,ast.Nonlocal)):
            if isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str):
                continue
            if isinstance(n,(ast.If,ast.While)):
                spans.append((n.lineno,n.test.end_lineno))
            else:
                spans.append((n.lineno,n.end_lineno))
    return spans


def actual_display(c,sources,cache):
    key=tuple(c["key"])
    path,_,begin,end=key
    if path not in cache:
        try:
            cache[path]={(f.lineno,f.end_lineno):f for f in ast.walk(ast.parse(sources[path]))
                         if isinstance(f,S162.FUNCTIONS)}
        except SyntaxError:
            cache[path]={}
    spans=executable_spans(cache[path].get((begin,end)))
    lo,hi=c["lines"]
    if c["source"] and any(lo<=u<=v<=hi for u,v in spans):
        return True
    if c.get("proof"):
        use=c["proof"]["points"][-1]
        lo,hi=use["lines"]
        return use["path"]==path and begin<=lo<=hi<=end and any(lo<=u<=v<=hi for u,v in spans)
    return False


def one_case(iid,packet,rows,sources,iface,cap):
    issue=packet["issue"]
    original=[key_from_row(c) for c in rows]
    assert len(original)==TAIL+1 and set(k[0] for k in original)<=set(packet["files"])
    anchors=original[:ANCHORS]
    graph,unknown,anchor_count=compile_graph(packet,sources,anchors)
    by_id={(g["member"][0],g["member"][1]) for g in graph}
    baseline=[candidate(c) for c in rows]
    old_keys={k[:2] for k in original}
    eligible=[g for g in graph if tuple(g["member"][:2]) not in old_keys]
    contrasts=[g for g in graph if g["pairs"]]
    absent=[g for g in eligible if g["pairs"]]
    absent_count=len(absent)
    cross_file=any(any(g["calls"][i]["path"]!=g["member"][0] for i in pair["sites"])
                   for g in contrasts for pair in g["pairs"])
    method=any("." in g["member"][1] for g in contrasts)
    replacements={a:baseline[-1] for a in ARMS}
    swapped=False
    replay="unneeded"
    chosen={}
    if absent:
        ranks=ranked_window(iid,set(packet["files"]),issue,original)
        if ranks is None:
            replay="top20_mismatch"
        else:
            replay="verified"
            eligible=[r for r in eligible if tuple(r["member"]) in ranks]
            absent=[r for r in absent if tuple(r["member"]) in ranks]
            if absent:
                a=min(eligible,key=lambda r:ranks[tuple(r["member"])])
                b=min(absent,key=lambda r:(-len(r["pairs"]),ranks[tuple(r["member"])]))
                for arm,r in (("A",a),("B",b)):
                    replacements[arm]=tail(r)
                    chosen[arm]={"key":r["member"],"original_rank":ranks[tuple(r["member"])],"contrast_pairs":len(r["pairs"])}
                swapped=True
    boards,tokens=fit(issue,baseline,replacements,cap,iface)
    original_prompt=S125.present(rows,iid)
    old_text=S125.build_prompt(issue,original_prompt)
    assert S125.m.estimate(old_text)==cap, iid
    assert all([tuple(c["key"]) for c in board[:ANCHORS]]==anchors for board in boards.values())
    assert all(len(board)==len(original) for board in boards.values())
    cache={}
    visible={a:[c["key"] for c in boards[a] if actual_display(c,sources,cache)] for a in ARMS}
    old_visible=[c["key"] for c in baseline if actual_display(c,sources,cache)]
    shown={a:bool(boards[a][-1].get("proof") and boards[a][-1]["proof"]["strict_contrast"]) for a in ARMS}
    return {"iid":iid,"snapshot_id":packet["snapshot_id"],"window_order_sha256":packet["window_order_sha256"],
            "anchor_bound":anchor_count,"bound_calls":sum(len(g["calls"]) for g in graph),
            "neighbors":len(by_id),"contrasts":len(contrasts),"off_table_contrasts":absent_count,
            "cross_file_contrast":cross_file,"method_contrast":method,
            "replay":replay,"swapped":swapped,"same_added":swapped and chosen["A"]["key"][:2]==chosen["B"]["key"][:2],
            "chosen":chosen,"contrast_shown":shown,"cap":cap,"tokens":tokens,"cards":boards,"baseline_visible":old_visible,
            "baseline_keys":[c["key"] for c in baseline],"visible":visible,"graph":graph,"unknown":unknown,
            "prompt_sha256":{a:S162.S146.sha(prompt(issue,boards[a],iface)) for a in ARMS}}


def prepare(out,limit):
    iface=S162.jload(INTERFACE)
    assert iface["summary_sha256"]==S153.text_hash(INTERFACE.with_name("summary.json"))
    ids=S162.jload(S163.OFFLINE/"sample.json")["ids"]
    old,source=S162.frozen_stage(S163.OFFLINE,"inputs",ids)
    source_rows={r["iid"]:r["cand"]["B"] for r in S153.jsonl(ORDINARY)}
    assert set(source_rows)==set(ids)
    budgets=S162.jload(OLD_BUDGETS)["per_prompt"]
    path=out/"preflight/rows.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    S153.freeze_file(out/"sample.json",{"ids":ids,"experiment":EXPERIMENT,"source_rows_sha256":source["rows_sha256"],
                     "candidate_rows_sha256":S153.text_hash(ORDINARY),"budget_sha256":S153.text_hash(OLD_BUDGETS),
                     "interface_sha256":S153.text_hash(INTERFACE),"runner_sha256":S153.text_hash(Path(__file__))})
    done=S153.clean_stage(path,ids)
    started=time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB,uri=True)) as db:
        for n,iid in enumerate(ids[:limit],1):
            p=S163.artifact(out,"preflight",iid)
            if iid in done:
                assert S155.digest(p)==done[iid]["packet_sha256"]
                continue
            assert S155.digest(S162.serial_file(S163.OFFLINE,iid))==old[iid]["packet_sha256"]
            packet=S162.load_packet(S163.OFFLINE,iid)
            sources=S163.sources_for(db,packet["snapshot_id"],packet["files"])
            record=one_case(iid,packet,source_rows[iid],sources,iface,budgets[f"{iid}:B"]["estimate"])
            sha=S163.write_packet(p,record)
            fields=("iid","anchor_bound","bound_calls","neighbors","contrasts","off_table_contrasts",
                    "swapped","same_added","replay","contrast_shown","cap","tokens","chosen","unknown",
                    "cross_file_contrast","method_contrast")
            S140.append(path,{**{k:record[k] for k in fields},"packet_sha256":sha})
            S153.progress("preflight",n,len(ids[:limit]),iid,started)
    if limit is None:
        rows=S153.indexed(path)
        assert set(rows)==set(ids)
        freeze={"tasks":len(rows),"rows_sha256":S153.text_hash(path),
                "bound_anchor_tasks":sum(bool(r["anchor_bound"]) for r in rows.values()),
                "tasks_with_bound_calls":sum(bool(r["bound_calls"]) for r in rows.values()),
                "bound_calls":sum(r["bound_calls"] for r in rows.values()),
                "contrast_tasks":sum(bool(r["contrasts"]) for r in rows.values()),
                "cross_file_contrast_tasks":sum(r["cross_file_contrast"] for r in rows.values()),
                "method_contrast_tasks":sum(r["method_contrast"] for r in rows.values()),
                "off_table_contrast_tasks":sum(bool(r["off_table_contrasts"]) for r in rows.values()),
                "swap_tasks":sum(r["swapped"] for r in rows.values()),
                "same_added_tasks":sum(r["same_added"] for r in rows.values()),
                "contrast_shown":{a:sum(r["contrast_shown"][a] for r in rows.values()) for a in ARMS},
                "replay":dict(Counter(r["replay"] for r in rows.values())),
                "over_budget":sum(max(r["tokens"].values())>r["cap"] for r in rows.values()),
                "max_pair_token_delta":max(abs(r["tokens"]["A"]-r["tokens"]["B"]) for r in rows.values()),
                "tokens":{a:sum(r["tokens"][a] for r in rows.values()) for a in ARMS}}
        S153.freeze_file(path.with_name("freeze.json"),freeze)
        print(json.dumps(freeze,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    p.add_argument("--limit",type=int)
    args=p.parse_args()
    warnings.filterwarnings("ignore",category=SyntaxWarning)
    S162.memguard.watch(S125.RSS_LIMIT)
    prepare(args.outdir,args.limit)


if __name__=="__main__":
    main()
