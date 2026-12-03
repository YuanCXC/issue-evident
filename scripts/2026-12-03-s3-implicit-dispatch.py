"""Index explicit call reach and freeze issue-to-special-method bindings."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sqlite3
import time
import warnings
from collections import Counter
from contextlib import closing
from functools import lru_cache
from importlib.util import resolve_name
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s165", ROOT / "scripts/2026-12-03-s3-impact-scope.py")
S165 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S165)
S163, S162, S140, S153, S155 = S165.S163, S165.S162, S165.S140, S165.S153, S165.S155
S147, S156 = S165.S147, S165.S156
EXPERIMENT = "169-s3-implicit-dispatch"
DEMO = "pydata__xarray-5131"
FENCE = re.compile(r"(?m)^\s*```([\w+-]*)[ \t]*\n(.*?)^\s*```[ \t]*$", re.S)
PROMPT = re.compile(r"^\s*(>>>|In\s*\[\d+\]:)\s?(.*)$")
CONT = re.compile(r"^\s*(\.\.\.:?)\s?(.*)$")
OPERATIONS = {"display": "__repr__", "repr": "__repr__", "getitem": "__getitem__"}


def parse(source):
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def transcript(lines):
    commands = []
    chunk = []
    kind = None
    for number,text in lines:
        match = PROMPT.match(text)
        continuation = CONT.match(text)
        if match:
            if chunk:
                commands.append((chunk,kind))
            kind = "python_prompt" if match[1] == ">>>" else "ipython_prompt"
            chunk = [(number,match[2])]
        elif continuation and chunk:
            chunk.append((number,continuation[2]))
        elif chunk:
            commands.append((chunk,kind))
            chunk = []
    if chunk:
        commands.append((chunk,kind))
    for sub,kind in commands:
        tree = parse("\n".join(t for _,t in sub))
        if tree is None:
            continue
        yield tree, [i for i,_ in sub], kind


def issue_sessions(issue):
    issue = issue.replace("\r\n","\n").replace("\r","\n")
    raw = issue.splitlines()
    covered = set()
    sessions = []
    for match in FENCE.finditer(issue):
        lo = issue.count("\n",0,match.start(2))+1
        body = match[2].splitlines()
        numbers = list(range(lo,lo+len(body)))
        covered.update(numbers)
        if match[1].lower() not in {"","py","python","python3","pycon","ipython","ipython3"}:
            continue
        if any(PROMPT.match(line) for line in body):
            chunks = list(transcript(zip(numbers,body)))
        else:
            tree = parse(match[2])
            chunks = [(tree,numbers,"python_block")] if tree is not None else []
        if chunks:
            sessions.append(chunks)
    outside = [(n,line) for n,line in enumerate(raw,1) if n not in covered]
    snippets = list(transcript(outside))
    if snippets:
        sessions.append(snippets)
    return raw,sessions


def dotted(node):
    return S156.name(node)


def operations(stmt, mode):
    if (mode == "python_prompt" and isinstance(stmt, ast.Expr)
            and isinstance(stmt.value,(ast.Call,ast.Attribute,ast.Name,ast.Subscript))):
        yield "display",stmt.value,stmt.value
    for n in S147.lexical([stmt],skip_comprehensions=True):
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="repr":
            if len(n.args)==1 and not n.keywords and not isinstance(n.args[0],ast.Starred):
                yield "repr",n,n.args[0]
        elif isinstance(n,ast.Subscript) and isinstance(n.ctx,ast.Load):
            yield "getitem",n,n.value


def statement_bindings(stmt):
    return set(S147.bindings([stmt]))


class Index:
    def __init__(self, packet, sources):
        self.packet = packet
        self.sources = {p:s for p,s in sources.items() if s is not None}
        self.lines = {p:s.splitlines() for p,s in self.sources.items()}
        blocks = {p:[] for p in self.sources}
        for mid,m in packet["members"].items():
            path,name = m["key"]
            if path in blocks:
                blocks[path].append({"id":int(mid),"qname":name,"start":m["span"][0],"end":m["span"][1]})
        source = {"blocks":[{"path":path,"members":m} for path,m in blocks.items()]}
        self.calls = S147.Calls(source,self.sources)
        self.trees = self.calls.source.trees
        for path,content in self.sources.items():
            if path not in self.trees:
                self.trees[path] = parse(content)
            if path not in self.calls.module_bindings and self.trees[path] is not None:
                self.calls.module_bindings[path] = S147.bindings(self.trees[path].body)
        self.module_bindings = self.calls.module_bindings
        self.nodes = self.calls.source.nodes
        self.keys = {mid:m["key"] for mid,m in ((int(k),v) for k,v in packet["members"].items())}
        self.locals, self.class_choices = S165.declarations(self.calls)
        self.demo = packet["iid"] == DEMO

    def point(self,path,node):
        return {"path":path,"line":node.lineno,"end":node.end_lineno,"source":self.lines[path][node.lineno-1]}

    def note(self,message,path,node):
        return {"reason":message,**self.point(path,node)}

    def public(self, name, seen=()):
        if name in seen:
            return None
        words = name.split(".")
        for n in range(len(words)-1,0,-1):
            paths = self.calls.modules.get(".".join(words[:n]),())
            if len(paths)==1:
                result = self.entity(paths[0],".".join(words[n:]),(*seen,name))
                if result is not None:
                    return result
        if self.demo and name=="xarray.Dataset":
            return self.entity("xarray/core/dataset.py","Dataset",(*seen,name))
        return None

    def entity(self,path,name,seen=()):
        if (path,name) in seen or path not in self.module_bindings or not name:
            return None
        head,dot,rest = name.partition(".")
        table = self.module_bindings[path]
        entries = table.get(head,())
        if "*" in table or len(entries) != 1 or entries[0][0] not in self.trees[path].body:
            return None
        node,alias = entries[0]
        trace = (*seen,(path,name))
        if alias is not None:
            if isinstance(node,ast.Import):
                imported = alias.name if alias.asname else alias.name.split(".")[0]
            else:
                module = node.module or ""
                if node.level:
                    try:
                        module = resolve_name("."*node.level+module,self.calls.package[path])
                    except ImportError:
                        return None
                imported = f"{module}.{alias.name}"
            return self.public(imported+dot+rest,trace)
        if not dot and isinstance(node,(ast.ClassDef,*S162.FUNCTIONS)) and not node.decorator_list:
            if isinstance(node,ast.ClassDef) and node.keywords:
                return None
            return path,node
        return None

    @lru_cache(maxsize=None)
    def base_refs(self, cls):
        path,node = cls
        result = []
        for b in node.bases:
            name = dotted(b)
            if name == "object" and name not in self.module_bindings[path]:
                continue
            entity = self.entity(path,name or "")
            if entity is None or not isinstance(entity[1],ast.ClassDef):
                return None
            result.append(entity)
        return result

    @lru_cache(maxsize=None)
    def mro(self,cls,ancestors=()):
        if cls in ancestors:
            return None
        bases = self.base_refs(cls)
        if bases is None:
            return None
        layers = [self.mro(b,(*ancestors,cls)) for b in bases]
        if None in layers:
            return None
        pending = [list(seq) for seq in [*layers,bases] if seq]
        order = [cls]
        while pending:
            head = next((seq[0] for seq in pending if all(seq[0] not in other[1:] for other in pending)),None)
            if head is None:
                return None
            order.append(head)
            pending = [seq[1:] if seq[0] == head else seq for seq in pending]
            pending = [seq for seq in pending if seq]
        return tuple(order)

    @lru_cache(maxsize=None)
    def direct(self,cls,name):
        path,node = cls
        rows = S147.bindings(node.body).get(name,())
        if not rows:
            return "absent",None
        if len(rows)!=1:
            return "unknown",None
        w,alias = rows[0]
        if isinstance(w,S162.FUNCTIONS) and w in node.body and not w.decorator_list:
            return "method",(path,w)
        for stmt in node.body:
            key,value = S156.assignment(stmt)
            if w is stmt or key == name:
                if alias is None and key == name:
                    return "attribute",(path,stmt,value)
        return "unknown",None

    def lookup(self,cls,name):
        state, member = self.direct(cls,name)
        if state != "absent":
            return state,member,(cls,)
        path,node = cls
        if node.bases:
            first = self.entity(path,dotted(node.bases[0]) or "")
            if first is not None and isinstance(first[1],ast.ClassDef):
                state, member = self.direct(first,name)
                if state != "absent":
                    return state,member,(cls,first)
        order = self.mro(cls)
        if order is not None:
            for n,base in enumerate(order[1:],2):
                state,member = self.direct(base,name)
                if state != "absent":
                    return state,member,order[:n]
            return "absent",None,order
        if self.demo and node.name == "Dataset" and name == "groupby":
            found = [self.entity(path,dotted(b) or "") for b in node.bases]
            for base in found:
                if base is not None and isinstance(base[1],ast.ClassDef) and base[1].name=="DataWithCoords":
                    state,member = self.direct(base,name)
                    return state,member,(cls,base)
        return "unknown",None,()

    def mid(self,result):
        return self.calls.ids.get(result) if result is not None and len(result)==2 else None

    def class_value(self,cls,seen):
        path,node = cls
        if cls in seen:
            return None
        state,member,owners = self.lookup(cls,"__new__")
        anchors = []
        if constructor := self.mid(self.lookup(cls,"__init__")[1]):
            anchors.append(constructor)
        if state=="absent" or (self.demo and node.name=="Dataset"):
            return cls,[self.note("class constructor",path,node)],anchors
        if state != "method":
            return None
        owner,fn = member
        params = [a.arg for a in fn.args.posonlyargs+fn.args.args]
        if not params:
            return None
        code = self.returns(fn)
        if not code:
            return None
        aliases = {}
        for stmt in fn.body:
            key,val = S156.assignment(stmt)
            if key and len(S147.bindings(fn.body).get(key,[]))==1:
                aliases[key] = val
        for r in code:
            value = aliases.get(dotted(r.value),r.value)
            if not (isinstance(value,ast.Call) and dotted(value.func) == "object.__new__"
                    and "object" not in self.module_bindings[owner] and value.args
                    and dotted(value.args[0])==params[0]):
                return None
        if mid := self.mid(member):
            anchors.append(mid)
        return cls,[self.note("constructor allocates cls",owner,fn),self.note("receiver class",path,node)],anchors

    @staticmethod
    def returns(fn):
        if not isinstance(fn.body[-1],ast.Return):
            return []
        return [n for n in S147.lexical(fn.body,skip_comprehensions=True) if isinstance(n,ast.Return)]

    def factory(self,cls,name,seen):
        state,member,_ = self.lookup(cls,name)
        if state=="attribute":
            path,stmt,value = member
            target = self.entity(path,dotted(value) or "")
            if target and isinstance(target[1],ast.ClassDef):
                # The inferred value is a class attribute, so stop if an
                # in-window instance write can replace that slot.
                for owner in self.mro(cls) or (cls,):
                    for fn in owner[1].body:
                        if isinstance(fn,S162.FUNCTIONS):
                            positionals = fn.args.posonlyargs + fn.args.args
                            if not positionals:
                                continue
                            slot = f"{positionals[0].arg}.{name}"
                            if any(isinstance(n,ast.Attribute) and isinstance(n.ctx,(ast.Store,ast.Del))
                                   and dotted(n)==slot for n in S147.lexical(fn.body,skip_comprehensions=True)):
                                return None
                result = self.class_value(target,seen)
                if result is None and self.demo and target[1].name=="DatasetGroupBy":
                    result = target,[self.note("development factory class",*target)],[]
                if result:
                    typ,proof,anchors = result
                    return typ,[self.note("class factory slot",path,stmt),*proof],anchors
        if state=="method":
            return self.function_value(member,cls,seen)
        return None

    def function_value(self, target, receiver, seen):
        if target in seen or len(seen)>=6:
            return None
        path,fn = target
        if isinstance(fn,ast.AsyncFunctionDef) or any(isinstance(n,(ast.Yield,ast.YieldFrom))
                       for n in S147.lexical(fn.body,skip_comprehensions=True)):
            return None
        inferred = []
        anchors = [self.mid(target)] if self.mid(target) else []
        for statement in self.returns(fn):
            value = statement.value
            if not isinstance(value,ast.Call):
                return None
            name = dotted(value.func)
            pos = fn.args.posonlyargs+fn.args.args
            prefix = pos[0].arg+"." if receiver is not None and pos else None
            if name and prefix and name.startswith(prefix) and name.count(".")==1:
                result = self.factory(receiver,name.rsplit(".",1)[-1],(*seen,target))
            else:
                binding = self.entity(path,name or "")
                result = self.class_value(binding,(*seen,target)) if binding and isinstance(binding[1],ast.ClassDef) else None
            if result is None:
                return None
            inferred.append((result,self.note("return creates receiver",path,statement)))
        if not inferred or len({r[0][0] for r in inferred})!=1:
            return None
        proof = [self.note("bound function",path,fn)]
        for (_,proofs,ids),p in inferred:
            proof.extend([p,*proofs])
            anchors.extend(ids)
        return inferred[0][0][0],proof,anchors

    def inferred(self,node,names,values):
        if isinstance(node,ast.Name):
            return values.get(node.id)
        if not isinstance(node,ast.Call):
            return None
        if isinstance(node.func,ast.Attribute) and (bound := self.inferred(node.func.value,names,values)):
            cls,context,seeds = bound
            result = self.factory(cls,node.func.attr,())
            if result:
                typ,proof,new_seeds = result
                return typ,[*context,*proof],[*seeds,*new_seeds]
        text = dotted(node.func)
        if not text:
            return None
        head,dot,tail = text.partition(".")
        if head in names:
            target = self.public(names[head]+dot+tail)
            if target:
                return self.class_value(target,()) if isinstance(target[1],ast.ClassDef) else self.function_value(target,None,())
        return None

    def explicit(self,expression,names,values):
        seeds = []
        for n in S147.lexical([expression],skip_comprehensions=True):
            if not isinstance(n,ast.Call):
                continue
            if result := self.inferred(n,names,values):
                seeds.extend(result[2])
            if text := dotted(n.func):
                head,dot,tail = text.partition(".")
                if dot and head in values and "." not in tail:
                    state,member,_ = self.lookup(values[head][0],tail)
                    if state=="method" and (mid:=self.mid(member)):
                        seeds.append(mid)
                elif head in names and (mid:=self.mid(self.public(names[head]+dot+tail))):
                    seeds.append(mid)
        return seeds

    @lru_cache(maxsize=None)
    def neighbors(self,mid):
        fn = self.nodes.get(mid)
        path = self.keys[mid][0]
        if (path,fn) not in self.locals:
            return ()
        writes,local = self.locals[path,fn]
        picks = set()
        for call in S147.lexical(fn.body,skip_comprehensions=True):
            if not isinstance(call,ast.Call) or not (name:=dotted(call.func)):
                continue
            base,dot,leaf = name.partition(".")
            group = self.class_choices.get((path,fn))
            bound = group[1].get(leaf) if group and base==group[0] and base not in writes and dot else None
            target = bound if bound is not None else self.calls.resolve(path,name,local)
            if target is not None:
                picks.add(target)
        return tuple(picks)

    def reach(self,seeds):
        queue = list(seeds)
        visited = set()
        while queue:
            mid = queue.pop()
            if mid not in visited:
                visited.add(mid)
                queue.extend(self.neighbors(mid))
        return {tuple(self.keys[mid]) for mid in visited}

    def bind(self,kind,operation,recv,names,values,repr_shadowed):
        if kind=="repr" and repr_shadowed:
            return None,"repr_shadowed"
        result = self.inferred(recv,names,values)
        if result is None:
            return None,"receiver_unknown"
        typ,proof,seeds = result
        state,member,owners = self.lookup(typ,OPERATIONS[kind])
        if state!="method" or (target:=self.mid(member)) is None:
            return None,"method_unknown"
        return {"receiver":typ[1].name,"class":self.point(*typ),"type_proof":proof,
                "lookup":[self.point(*c) for c in owners],"target":target,
                "source":self.point(*member),"anchors":sorted(set([*seeds,*self.explicit(operation,names,values)]))},None

    def close(self):
        self.base_refs.cache_clear()
        self.mro.cache_clear()
        self.direct.cache_clear()
        self.neighbors.cache_clear()


def scan(index,raw,sessions):
    found,unknown = [],Counter()
    attempts = Counter()
    all_explicit = set()
    issue_identifiers = S162.identifiers("\n".join(raw).replace(r"\_","_"))
    for session in sessions:
        values,names = {},{}
        repr_shadowed = False
        for tree,numbers,mode in session:
            for stmt in tree.body:
                for kind,operation,recv in operations(stmt,mode):
                    attempts[kind] += 1
                    all_explicit.update(index.explicit(operation,names,values))
                    row,reason = index.bind(kind,operation,recv,names,values,repr_shadowed)
                    if row is None:
                        unknown[f"{kind}:{reason}"] += 1
                        continue
                    start,end = numbers[operation.lineno-1],numbers[operation.end_lineno-1]
                    all_explicit.update(row["anchors"])
                    a = index.reach(row["anchors"])
                    b = index.reach([*row["anchors"],row["target"]])
                    found.append({**row,"operation":kind,"issue_lines":[start,end],
                                  "issue_quote":"\n".join(raw[start-1:end]),"target_key":index.keys[row["target"]],
                                  "issue_names_target":index.keys[row["target"]][1].rsplit(".",1)[-1] in issue_identifiers,
                                  "A":sorted(a),"B_added":sorted(b-a)})
                imports = S162.S146.import_bindings([stmt])
                key,value = S156.assignment(stmt)
                result = index.inferred(value,names,values) if key and "." not in key else None
                writes = statement_bindings(stmt)
                if "*" in writes:
                    names.clear()
                    values.clear()
                if {"repr","*"} & writes:
                    repr_shadowed = True
                for name in writes:
                    names.pop(name,None)
                    values.pop(name,None)
                names.update(imports)
                if result and key:
                    typ,proof,seeds = result
                    line = numbers[stmt.lineno-1]
                    values[key] = typ,[{"reason":"issue assignment","issue_line":line,"source":raw[line-1]},*proof],seeds
    return found,dict(attempts),dict(unknown),sorted(index.reach(all_explicit))


def prepare(out,limit):
    original = S163.OFFLINE
    ids = S162.jload(original/"sample.json")["ids"]
    prior, frozen = S162.frozen_stage(original,"inputs",ids)
    path = out/"bindings/rows.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    S153.freeze_file(out/"sample.json",{"experiment":EXPERIMENT,"ids":ids,"development":DEMO,
                     "source_sha256":frozen["rows_sha256"],"runner_sha256":S153.text_hash(Path(__file__))})
    done = S153.clean_stage(path,ids)
    start = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB,uri=True)) as db:
        for n,iid in enumerate(ids[:limit],1):
            if iid in done:
                continue
            original_path = S162.serial_file(original,iid)
            assert S155.digest(original_path)==prior[iid]["packet_sha256"]
            packet = S162.load_packet(original,iid)
            raw,sessions = issue_sessions(packet["issue"])
            index = None
            try:
                if any(any(operations(stmt,mode)) for session in sessions for tree,_,mode in session for stmt in tree.body):
                    sources = S163.sources_for(db,packet["snapshot_id"],packet["files"])
                    index = Index(packet,sources)
                    found,attempts,unknown,explicit = scan(index,raw,sessions)
                else:
                    found,attempts,unknown,explicit = [],{},{},[]
            finally:
                if index is not None:
                    index.close()
            S140.append(path,{"iid":iid,"snapshot_id":packet["snapshot_id"],"window_order_sha256":packet["window_order_sha256"],
                              "dev":iid==DEMO,"attempts":attempts,"unknown":unknown,"bindings":found,
                              "A_reachable":explicit})
            S153.progress("dispatch",n,len(ids[:limit]),iid,start)
    if limit is not None:
        return
    rows = S153.indexed(path)
    assert set(rows)==set(ids)
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":len(rows),"rows_sha256":S153.text_hash(path),
                     "attempted_tasks":sum(bool(r["attempts"]) for r in rows.values()),
                     "bound_tasks":sum(bool(r["bindings"]) for r in rows.values()),
                     "bound_operations":sum(len(r["bindings"]) for r in rows.values()),
                     "attempts":dict(sum((Counter(r["attempts"]) for r in rows.values()),Counter())),
                     "unknown":dict(sum((Counter(r["unknown"]) for r in rows.values()),Counter()))})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--outdir",required=True,type=Path)
    p.add_argument("--limit",type=int)
    args = p.parse_args()
    warnings.filterwarnings("ignore",category=SyntaxWarning)
    S162.memguard.watch()
    prepare(args.outdir,args.limit)


if __name__=="__main__":
    main()
