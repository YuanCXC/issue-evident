"""Freeze matched issue-anchored source fragments before opening evaluation labels."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sqlite3
import time
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, script):
    spec = importlib.util.spec_from_file_location(name, ROOT/"scripts"/script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S169 = load("s169","2026-12-03-s3-implicit-dispatch.py")
S168 = load("s168","2026-12-03-s3-string-ids.py")
R165 = S168.R165
S162,S163,S140,S153,S155 = R165.S162,R165.S163,R165.S140,R165.S153,R165.S155
S125,S147 = R165.S125,S169.S147
EXPERIMENT = "171-s3-issue-effect-excerpts"
INTERFACE = S162.RUNS/"168-s3-string-ids/20261203T143256-pilot/interface.json"
ORDINARY = S162.REF125.parent/"20261126-candidates/candidates.jsonl"
ARMS = ("A","B")
TOKEN_DELTA = 2
MAX_SPAN = 12
TOKENIZER_SHA256 = "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"


def literal(node):
    if node is None:
        return False
    try:
        ast.literal_eval(node)
    except (TypeError,ValueError):
        return False
    return True


def field_name(node):
    if isinstance(node,ast.Attribute):
        return node.attr
    if isinstance(node,ast.Subscript) and isinstance(node.slice,ast.Constant) and isinstance(node.slice.value,str):
        return node.slice.value if node.slice.value.isidentifier() else None
    return None


def read_anchors(issue):
    raw,sessions = S169.issue_sessions(issue)
    found = {}
    for session in sessions:
        for tree,lines,_ in session:
            for n in sorted(ast.walk(tree),key=lambda child:(getattr(child,"lineno",0),getattr(child,"col_offset",0))):
                terms = []
                if isinstance(n,ast.Call):
                    terms.extend((k.arg,"argument",k) for k in n.keywords if k.arg and literal(k.value))
                if isinstance(n,(ast.Assign,ast.AnnAssign)) and literal(n.value):
                    targets = n.targets if isinstance(n,ast.Assign) else [n.target]
                    terms.extend((f,"field",t) for t in targets if (f:=field_name(t)))
                for term,kind,node in terms:
                    i = lines[node.lineno-1]
                    row={"name":term,"kind":kind,"issue_line":i,"quote":raw[i-1]}
                    if term not in found or i<found[term]["issue_line"]:
                        found[term]=row
    for i,line in enumerate(raw,1):
        for token in re.findall(r"`([^`]+)`",line):
            tree=S169.parse(token)
            if tree is None:
                continue
            settings=[]
            for n in ast.walk(tree):
                if isinstance(n,ast.Call):
                    settings.extend(k.arg for k in n.keywords if k.arg and literal(k.value))
                if isinstance(n,ast.Assign) and len(n.targets)==1 and literal(n.value):
                    if isinstance(n.targets[0],ast.Name):
                        settings.append(n.targets[0].id)
                    elif key:=field_name(n.targets[0]):
                        settings.append(key)
            for term in settings:
                if term not in found or i<found[term]["issue_line"]:
                    found[term]={"name":term,"kind":"inline_setting","issue_line":i,"quote":line}
    return sorted(found.values(),key=lambda a:a["issue_line"])


def is_atom(node,anchor,formal):
    return (isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load) and formal and node.id==anchor
            or isinstance(node,(ast.Attribute,ast.Subscript)) and isinstance(node.ctx,ast.Load) and field_name(node)==anchor)


def walk(node):
    return S147.lexical([node],skip_comprehensions=True) if node is not None else ()


def reads(node,anchor,formal,alias=None):
    return any(is_atom(n,anchor,formal) or (
               alias is not None and isinstance(n,ast.Name) and n.id==alias and isinstance(n.ctx,ast.Load))
               for n in walk(node))


def explicit_sources(stmt,anchor,formal):
    leaves = [n for n in walk(stmt) if is_atom(n,anchor,formal)]
    return sorted({n.lineno for n in leaves})


def raw_forward(node,anchor,formal):
    if not isinstance(node,ast.Call) or any(isinstance(a,ast.Starred) for a in node.args):
        return False
    args = [*node.args,*(a.value for a in node.keywords if a.arg is not None)]
    return any(is_atom(a,anchor,formal) for a in args)


def effect(stmt, anchor, formal, alias=None):
    def dependent(node):
        if alias is not None:
            return any(isinstance(n,ast.Name) and n.id==alias and isinstance(n.ctx,ast.Load) for n in walk(node))
        return reads(node,anchor,formal)

    if isinstance(stmt,(ast.Return,ast.Raise)):
        value = stmt.value if isinstance(stmt,ast.Return) else stmt.exc
        if dependent(value):
            if isinstance(stmt,ast.Return) and raw_forward(value,anchor,formal) and alias is None:
                return "forward",stmt.lineno
            return ("return" if isinstance(stmt,ast.Return) else "raise"),stmt.lineno
    if isinstance(stmt,(ast.Assign,ast.AnnAssign,ast.AugAssign)):
        targets = stmt.targets if isinstance(stmt,ast.Assign) else [stmt.target]
        if any(isinstance(t,(ast.Attribute,ast.Subscript)) for t in targets) and dependent(stmt.value):
            return "state_write",stmt.lineno
    if isinstance(stmt,ast.Expr) and alias is None and raw_forward(stmt.value,anchor,formal):
        return "forward",stmt.lineno
    if isinstance(stmt,(ast.If,ast.While)) and dependent(stmt.test):
        for branch in (*stmt.body,*stmt.orelse):
            if isinstance(branch,(ast.Return,ast.Raise)):
                return ("guarded_return" if isinstance(branch,ast.Return) else "guarded_raise"),branch.lineno
            if isinstance(branch,(ast.Assign,ast.AnnAssign,ast.AugAssign)):
                targets = branch.targets if isinstance(branch,ast.Assign) else [branch.target]
                if any(isinstance(t,(ast.Attribute,ast.Subscript)) for t in targets):
                    return "guarded_write",branch.lineno
    return None


def subblocks(stmt):
    if isinstance(stmt,(*S162.FUNCTIONS,ast.ClassDef)):
        return
    for name in ("body","orelse","finalbody"):
        seq = getattr(stmt,name,None)
        if isinstance(seq,list) and seq and isinstance(seq[0],ast.stmt):
            yield seq
    for nested in (*getattr(stmt,"handlers",()),*getattr(stmt,"cases",())):
        if nested.body:
            yield nested.body


def options(fn,source,term):
    formals = {p.arg for p in ast.walk(fn.args) if isinstance(p,ast.arg)}
    options_by_span = {}

    def add(statements,lines,proof,alias):
        start,end = statements[0].lineno,statements[-1].end_lineno
        if (not lines or end-start+1>MAX_SPAN
                or any(isinstance(s,(*S162.FUNCTIONS,ast.ClassDef)) for s in statements)):
            return
        span = (start,end)
        row = {"lines":list(span),"n_statements":len(statements),"anchors":sorted(set(lines)),
               "source":"\n".join(source[start-1:end]),"effect":proof[0] if proof else None,
               "sink_line":proof[1] if proof else None,"alias":alias}
        if span not in options_by_span or proof is not None:
            options_by_span[span] = row

    def visit(seq,alive):
        aliases = {}
        anchored = []
        for i,stmt in enumerate(seq):
            if isinstance(stmt,(*S162.FUNCTIONS,ast.ClassDef)):
                continue
            direct = explicit_sources(stmt,term,alive)
            proof = effect(stmt,term,alive)
            add([stmt],direct,proof,None)
            anchored.append((i,direct))
            for alias,(j,earlier) in list(aliases.items()):
                if i-j>=MAX_SPAN:
                    continue
                if alias_proof := effect(stmt,term,False,alias):
                    if reads(stmt,term,False,alias):
                        add(seq[j:i+1],earlier,alias_proof,alias)
            # Matching controls may be short contiguous groups of complete
            # statements that contain the same anchor and number of statements.
            for j, earlier in reversed(anchored[:-1]):
                if stmt.end_lineno-seq[j].lineno+1>MAX_SPAN:
                    break
                add(seq[j:i+1],[*earlier,*direct],None,None)
            store = set(S147.bindings([stmt]))
            branch_alive = alive and term not in store
            for child in subblocks(stmt):
                visit(child,branch_alive)
            for k in store:
                aliases.pop(k,None)
            if isinstance(stmt,(ast.Assign,ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt,ast.Assign) else [stmt.target]
                if (len(targets)==1 and isinstance(targets[0],ast.Name) and stmt.value is not None
                        and reads(stmt.value,term,alive)):
                    aliases[targets[0].id] = (i,direct)
            alive = branch_alive

    visit(fn.body,term in formals)
    return sorted(options_by_span.values(),key=lambda r:(r["lines"],r["n_statements"]))


def find_functions(content):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore",SyntaxWarning)
        try:
            tree=ast.parse(content)
        except SyntaxError:
            return {}
    return {(n.lineno,n.end_lineno):n for n in ast.walk(tree) if isinstance(n,S162.FUNCTIONS)}


def card(source,preview,excerpt):
    return {"id":source["id"],"path":source["path"],"qname":source["qname"],
            "lines":excerpt["lines"] if excerpt else preview["lines"],
            "source":excerpt["source"] if excerpt else preview["source"]}


def pair_options(rows,count):
    if not rows:
        return None,None
    lengths = [count(r["source"]) for r in rows]
    options = [i for i,r in enumerate(rows) if r["effect"]]
    options.sort(key=lambda i:(rows[i]["effect"]=="forward",rows[i]["alias"] is not None,i))
    for bi in options:
        b = rows[bi]
        matches = [i for i,a in enumerate(rows) if a["n_statements"]==b["n_statements"]
                   and abs(lengths[i]-lengths[bi])<=TOKEN_DELTA]
        if matches:
            ai = matches[0]
            return rows[ai],b
    return rows[0],rows[0]


class Meter:
    def __init__(self,path,system):
        from tokenizers import Tokenizer

        assert S155.digest(path)==TOKENIZER_SHA256
        self.tokenizer = Tokenizer.from_file(str(path))
        self.chat_prefix = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n"
        self.chat_suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    def count(self,text):
        return len(self.tokenizer.encode(text,add_special_tokens=False).ids)

    def prompt(self,text):
        return self.count(self.chat_prefix+text+self.chat_suffix)


def build(packet,listed,original,sources,interface,meter):
    issue=packet["issue"]
    anchors=read_anchors(issue)
    candidates = {m["id"]:m for m in listed}
    assert len({(m["path"],m["qname"]) for m in listed})==len(listed)
    assert all(m["path"] in packet["files"] for m in listed)
    indexed={p:find_functions(raw) for p,raw in sources.items()}
    lines={p:raw.splitlines() for p,raw in sources.items()}
    raw_cards=[]
    option_table=defaultdict(dict)
    spans={(c["path"],c["qname"],c["start"]):c["end"] for c in original}
    for number,preview in candidates.items():
        source={**preview,"id":interface["encoding"][str(number)]}
        raw_cards.append(source)
        path,q=source["path"],source["qname"]
        if path not in indexed:
            continue
        start=preview["lines"][0]
        fn=indexed[path].get((start,spans[path,q,start]))
        if fn is None:
            continue
        for anchor in anchors:
            name=anchor["name"]
            if rows:=options(fn,lines[path],name):
                option_table[name][source["id"]]=rows
    selected=max((a for a in anchors if len(option_table[a["name"]])>=2),
                 key=lambda a:len(option_table[a["name"]]),default=None)
    a_cards,b_cards=[],[]
    evidence={}
    for c in raw_cards:
        vid=c["id"]
        choices=option_table[selected["name"]].get(vid,[]) if selected else []
        a,b=pair_options(choices,meter.count)
        a_cards.append(card(c,c,a))
        b_cards.append(card(c,c,b))
        if a is not None:
            evidence[vid]={"key":[c["path"],c["qname"]],"A":a,"B":b}

    def render(cards):
        return interface["instruction"]+json.dumps({"issue":issue,"candidates":cards},ensure_ascii=False,separators=(",",":"))

    def measurement():
        pa,pb=render(a_cards),render(b_cards)
        return {"A":pa,"B":pb},{"A":meter.prompt(pa),"B":meter.prompt(pb)}

    prompts,tokens=measurement()
    for j in range(len(b_cards)-1,-1,-1):
        if abs(tokens["A"]-tokens["B"])<=TOKEN_DELTA:
            break
        if b_cards[j]!=a_cards[j]:
            b_cards[j]=a_cards[j]
            evidence[b_cards[j]["id"]]["B"]=evidence[b_cards[j]["id"]]["A"]
            prompts,tokens=measurement()
    assert abs(tokens["A"]-tokens["B"])<=TOKEN_DELTA
    changed=[a["id"] for a,b in zip(a_cards,b_cards) if a!=b]
    new_effect=[]
    for vid in changed:
        e=evidence[vid]
        line=e["B"]["sink_line"]
        assert e["A"]["n_statements"]==e["B"]["n_statements"] and e["B"]["effect"]
        if line is not None and not e["A"]["lines"][0]<=line<=e["A"]["lines"][1]:
            new_effect.append(vid)
    keys={c["id"]:[c["path"],c["qname"]] for c in raw_cards}
    return {"iid":packet["iid"],"snapshot_id":packet["snapshot_id"],"window_order_sha256":packet["window_order_sha256"],
            "selected_anchor":selected,"anchors":anchors,"candidate_order":list(keys),"keys":keys,
            "changed":changed,"new_effect":new_effect,"evidence":evidence,"prompts":prompts,"prompt_tokens":tokens}


def prepare(out,tokenizer_path):
    iface=S162.jload(INTERFACE)
    assert iface["summary_sha256"]==S153.text_hash(INTERFACE.with_name("summary.json"))
    config=iface["request_config"]
    assert config=={"model":S125.MODEL,"system":R165.P.SYSTEM,"temperature":0.3,"max_tokens":R165.P.MAX_OUTPUT,
                    "enable_thinking":False,"response_format":"json_object"}
    meter=Meter(tokenizer_path,config["system"])
    ids=S162.jload(S163.OFFLINE/"sample.json")["ids"]
    old,manifest=S162.frozen_stage(S163.OFFLINE,"inputs",ids)
    ordinary={r["iid"]:r["cand"]["B"] for r in S153.jsonl(ORDINARY)}
    assert set(ordinary)==set(ids)
    path=out/"preflight/rows.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    S153.freeze_file(out/"sample.json",{"ids":ids,"experiment":EXPERIMENT,"arms":list(ARMS),
                     "interface_sha256":S153.text_hash(INTERFACE),"request_config":config,
                     "candidate_rows_sha256":S153.text_hash(ORDINARY),"window_rows_sha256":manifest["rows_sha256"],
                     "tokenizer_sha256":TOKENIZER_SHA256,"runner_sha256":S153.text_hash(Path(__file__))})
    done=S153.clean_stage(path,ids)
    started=time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB,uri=True)) as db:
        for n,iid in enumerate(ids,1):
            p=S163.artifact(out,"preflight",iid)
            if iid in done:
                assert S155.digest(p)==done[iid]["packet_sha256"]
                continue
            assert S155.digest(S162.serial_file(S163.OFFLINE,iid))==old[iid]["packet_sha256"]
            packet=S162.load_packet(S163.OFFLINE,iid)
            originals=ordinary[iid]
            unique={}
            for card_ in S125.present(originals,iid):
                unique.setdefault((card_["path"],card_["qname"]),card_)
            listed=[{**c,"id":i} for i,c in enumerate(unique.values(),1)]
            assert len(listed)>=iface["required_distinct_ids"],iid
            files=list(dict.fromkeys(c["path"] for c in listed))
            sources=S163.sources_for(db,packet["snapshot_id"],files) if read_anchors(packet["issue"]) else {}
            result=build(packet,listed,originals,sources,iface,meter)
            sha=S163.write_packet(p,result)
            S140.append(path,{"iid":iid,"packet_sha256":sha,"anchors":len(result["anchors"]),
                              "with_bound_anchor":bool(result["selected_anchor"]),"changed":len(result["changed"]),
                              "duplicate_cards":len(originals)-len(listed),
                              "new_effect":len(result["new_effect"]),"tokens":result["prompt_tokens"]})
            S153.progress("excerpts",n,len(ids),iid,started)
    rows=S153.indexed(path)
    assert set(rows)==set(ids)
    freeze={"tasks":len(rows),"rows_sha256":S153.text_hash(path),"sample_sha256":S153.text_hash(out/"sample.json"),
            "anchor_tasks":sum(bool(r["anchors"]) for r in rows.values()),
            "bound_anchor_tasks":sum(r["with_bound_anchor"] for r in rows.values()),
            "changed_tasks":sum(bool(r["changed"]) for r in rows.values()),"changed_functions":sum(r["changed"] for r in rows.values()),
            "duplicate_cards":sum(r["duplicate_cards"] for r in rows.values()),
            "new_effect_functions":sum(r["new_effect"] for r in rows.values()),
            "prompt_tokens":{a:sum(r["tokens"][a] for r in rows.values()) for a in ARMS},
            "max_paired_token_delta":max(abs(r["tokens"]["A"]-r["tokens"]["B"]) for r in rows.values())}
    S153.freeze_file(path.with_name("freeze.json"),freeze)
    print(json.dumps(freeze,indent=2),flush=True)


def score(out):
    ids=S162.jload(out/"sample.json")["ids"]
    inputs,freeze=S162.frozen_stage(out,"preflight",ids)
    replay,proof=S162.frozen_stage(S162.REF159,"replay",ids)
    gold=S162.R159.frozen_gold(S162.REF159)
    old=S153.indexed(S162.REF125/"rows.jsonl")
    gold_hash=S153.text_hash(S162.REF159/"gold/rows.jsonl")
    assert set(ids)==set(gold)==set(old) and proof["gold_sha256"]==gold_hash
    path=out/"score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    for iid in ids:
        p=S163.artifact(out,"preflight",iid)
        assert S155.digest(p)==inputs[iid]["packet_sha256"]
        r,ref=S163.load_packet(p),replay[iid]
        assert (r["snapshot_id"],r["window_order_sha256"])==(ref["snapshot_id"],ref["window_order_sha256"])
        targets=set(map(tuple,ref["new_targets_window"]))
        assert targets <= set(map(tuple,gold[iid]["targets"]))
        keys={i:tuple(k) for i,k in r["keys"].items()}
        historical=targets & set(map(tuple,old[iid]["arms"]["B"]["final"][:10]))
        row={"iid":iid,"targets":sorted(targets),"125_B_hits":sorted(historical),
             "changed":bool(r["changed"]),"changed_functions":[keys[k] for k in r["changed"]],
             "new_evidence_targets":sorted(targets & {keys[k] for k in r["new_effect"]}),
             "candidate_targets":sorted(targets & set(keys.values()))}
        row=json.loads(json.dumps(row))
        if iid in done:
            assert row==done[iid]
        else:
            S140.append(path,row)
    rows=S153.indexed(path)
    summary={"tasks":len(rows),"rows_sha256":S153.text_hash(path),"preflight_rows_sha256":freeze["rows_sha256"],
             "gold_sha256":gold_hash,"targets":sum(len(r["targets"]) for r in rows.values()),
             "125_B_hits":sum(len(r["125_B_hits"]) for r in rows.values()),
             "new_evidence_targets":sum(len(r["new_evidence_targets"]) for r in rows.values()),
             "new_evidence_target_tasks":sum(bool(r["new_evidence_targets"]) for r in rows.values()),
             "changed_tasks":sum(r["changed"] for r in rows.values()),"model_requests":0,"issue_executions":0}
    S153.freeze_file(path.with_name("freeze.json"),summary)
    print(json.dumps(summary,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    p.add_argument("--tokenizer",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    prepare(args.outdir,args.tokenizer)
    score(args.outdir)


if __name__=="__main__":
    main()
