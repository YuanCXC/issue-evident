"""Conservative, task-local Python source facts for the matched ablations."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from functools import cache
from inspect import Parameter, Signature
import re

from curaloc import dotted
from mechanisms import Sources, body_nodes, terms


PARAMETER_CLAIM = re.compile(r'\b(?:accepts|takes|has)\s+(?:(?:an?|the)\s+)?(?:(?:keyword\s+)?(?:argument|parameter)\s+)`([A-Za-z_]\w*)`', re.I)


class Relations(Sources):
    def __init__(self, repo):
        super().__init__(repo)
        self.facts = cache(self.collect)

    def source_terms(self, sid):
        return terms(self.repo.source_window(sid))

    def resolve_call(self, sid, name):
        return self.repo.resolve(self.symbols[sid], name) if name else None

    def collect(self, sid):
        symbol = self.symbols[sid]
        node = self.node(sid)
        window = self.window(sid)
        reads, writes, calls, handlers, raised, locals_read = set(), set(), [], [], set(), set()
        for item in body_nodes(node):
            if getattr(item, 'lineno', 0) not in window:
                continue
            if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load):
                locals_read.add(item.id)
            elif (isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name)
                  and item.value.id == 'self' and symbol.owner is not None):
                if isinstance(item.ctx, ast.Load):
                    reads.add(item.attr)
                elif isinstance(item.ctx, ast.Store):
                    writes.add(item.attr)
            elif isinstance(item, ast.Call) and item.end_lineno in window:
                called = dotted(item.func)
                target = self.resolve_call(sid, called)
                if target is not None and target != sid and self.symbols[target].kind in ('method', 'function'):
                    calls.append((target, called, item))
            elif isinstance(item, ast.Try):
                handlers.append(item)
            elif isinstance(item, ast.Raise) and item.exc:
                name = dotted(item.exc.func if isinstance(item.exc, ast.Call) else item.exc)
                if name:
                    raised.add(name)
        return reads, writes, calls, handlers, raised, locals_read

    def bound_arguments(self, source, target, call_name, call):
        if any(isinstance(value, ast.Starred) for value in call.args) or any(arg.arg is None for arg in call.keywords):
            return {}
        caller, callee = self.symbols[source], self.symbols[target]
        inputs = list(call.args)
        # Resolve binding for a same-class self.method call or an undecorated function.
        definition = self.node(target)
        if definition.decorator_list:
            return {}
        if callee.kind == 'method':
            if callee.owner != caller.owner or not call_name.startswith('self.'):
                return {}
            inputs.insert(0, None)
        args = definition.args
        positional = [*args.posonlyargs, *args.args]
        default_from = len(positional) - len(args.defaults)
        parameters = [Parameter(arg.arg, Parameter.POSITIONAL_ONLY if i < len(args.posonlyargs)
                                else Parameter.POSITIONAL_OR_KEYWORD,
                                default=Parameter.empty if i < default_from else None)
                      for i, arg in enumerate(positional)]
        if args.vararg:
            parameters.append(Parameter(args.vararg.arg, Parameter.VAR_POSITIONAL))
        parameters.extend(Parameter(arg.arg, Parameter.KEYWORD_ONLY, default=Parameter.empty if default is None else None)
                          for arg, default in zip(args.kwonlyargs, args.kw_defaults))
        if args.kwarg:
            parameters.append(Parameter(args.kwarg.arg, Parameter.VAR_KEYWORD))
        try:
            bound = Signature(parameters).bind(*inputs, **{kw.arg: kw.value for kw in call.keywords})
        except ValueError:
            return {}
        except TypeError:
            return {}
        return {name: terms(ast.unparse(value)) | terms(name) for name, value in bound.arguments.items()
                if isinstance(value, ast.AST) and name in self.facts(target)[-1]}

    def graph(self, sids):
        """Fact records indexed by oriented endpoints, with only local evidence windows."""
        connections = defaultdict(dict)
        allowed = set(sids)
        field_readers, field_writers = defaultdict(list), defaultdict(list)
        for source in sids:
            symbol = self.symbols[source]
            reads, writes, calls, handlers, _, _ = self.facts(source)
            for field in reads:
                field_readers[symbol.owner, field].append(source)
            for field in writes:
                field_writers[symbol.owner, field].append(source)
            for target, call_name, call in calls:
                if target not in allowed or source == target:
                    continue
                edge = connections[source].setdefault(target, defaultdict(set))
                edge['call'].add(call_name)
                bound = self.bound_arguments(source, target, call_name, call)
                for name, value in bound.items():
                    edge['argument'].update({name, *value})
                raises = self.facts(target)[4]
                for tr in handlers:
                    if not any(stmt.lineno <= call.lineno <= stmt.end_lineno for stmt in tr.body):
                        continue
                    types = {name for h in tr.handlers if h.lineno in self.window(source)
                             for node in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type])
                             if (name := dotted(node))}
                    edge['exception'].update(raises & types)
        for key, writers in field_writers.items():
            for writer in writers:
                for reader in field_readers[key]:
                    if writer != reader:
                        connections[writer].setdefault(reader, defaultdict(set))['state'].add(key[1])
        return connections

    def conflicts(self, starts, assessments):
        issues = defaultdict(list)
        for sid, (action, hypothesis) in starts.items():
            sym = self.symbols[sid]
            if action == 'expand_local' and sym.kind == 'function' and sym.owner is None:
                issues[sid].append('expand_local_without_class')
            if sym.kind not in ('function', 'method'):
                continue
            args = self.node(sid).args
            if args.kwarg is not None:
                continue
            known = {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
            known.update(arg.arg for arg in (args.vararg, args.kwarg) if arg is not None)
            subject = sym.name.rsplit('.', 1)[-1]
            for text in (hypothesis, assessments.get(sid, {}).get('reason', '')):
                for match in PARAMETER_CLAIM.finditer(text):
                    prefix = text[:match.start()]
                    if re.search(rf'\b{re.escape(subject)}`?\s*$', prefix) and match[1] not in known:
                        issues[sid].append(f'absent_parameter:{match[1]}')
        return {sid: reasons for sid, reasons in issues.items() if reasons}


def between(graph, left, right, kinds):
    return set().union(*(graph.get(a, {}).get(b, {}).get(kind, ()) for a, b in [(left, right), (right, left)]
                         for kind in kinds))


def state_strength(graph, anchors, candidates, kinds, query=()):
    result = Counter()
    query = set(query)
    for candidate in candidates:
        for anchor in anchors:
            facts = between(graph, candidate, anchor, kinds)
            if facts:
                result[candidate] += 1 + len(set().union(*(terms(name) for name in facts)) & query)
    return result
