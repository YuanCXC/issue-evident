"""No-label CuraLoc source selection mechanisms for paired replay."""
from __future__ import annotations

import ast
from collections import Counter
from functools import cache
import math

from curaloc import L, array, dotted
from multiquery import title_of
from pool import tokenize_text


EXTRA = 2
SKELETON_LINES = 12
STOP = set('about after again also and are been before being both but can could does each for from had '
           'has have how into its may more must not only other should some than that the their them then '
           'there these they this those through use used using was were what when where which will with '
           'would error issue function method file code value values return returns result'.split())

STRUCTURE = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.With, ast.AsyncWith,
             ast.IfExp, ast.ExceptHandler, ast.Match, ast.match_case, ast.Assert, ast.Return, ast.Raise,
             ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Call, ast.Yield, ast.YieldFrom)
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
TYPE_CUES = (
    ((ast.If, ast.IfExp, ast.Match, ast.Assert), {'check', 'condition', 'valid', 'validate', 'none', 'empty', 'invalid'}),
    ((ast.Raise, ast.Try, ast.TryStar, ast.ExceptHandler), {'error', 'exception', 'raise', 'fail', 'warning', 'warn'}),
    ((ast.Assign, ast.AnnAssign, ast.AugAssign), {'state', 'cache', 'store', 'update', 'set', 'reset', 'mutate'}),
    ((ast.Call,), {'call', 'pass', 'argument', 'parameter', 'invoke', 'dispatch', 'delegate'}),
    ((ast.Return, ast.Yield, ast.YieldFrom), {'return', 'output', 'result', 'yield', 'response', 'produce'}),
)


def terms(text):
    return {word for word in tokenize_text(text) if len(word) >= 3 and word not in STOP}


def body_nodes(function):
    yield from walk_body(function.body)


def walk_body(nodes):
    for node in nodes:
        if not isinstance(node, SCOPES):
            yield node
            yield from walk_body(ast.iter_child_nodes(node))


class Sources:
    def __init__(self, repo):
        self.repo = repo
        self.symbols = repo.symbols
        # Store caches per task so a snapshot can be released before the next one.
        self.lines = cache(lambda path: repo.source[path].splitlines())
        self.functions = cache(self.functions_in)

    def functions_in(self, path):
        return {node.lineno: node for node in ast.walk(ast.parse(self.repo.source[path], filename=path))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

    def node(self, sid):
        sym = self.symbols[sid]
        return self.functions(sym.path)[sym.start]

    def window(self, sid):
        sym = self.symbols[sid]
        first = max(1, sym.start - 3)
        last = min(len(self.lines(sym.path)), sym.end + 3, first + L - 1)
        return range(first, last + 1)

    def text(self, sid, lines):
        source = self.lines(self.symbols[sid].path)
        return '\n'.join(source[line - 1] for line in lines)

    def reopening(self, shown, eligible, issue):
        allowed = set(eligible)
        linked, bound = Counter(), Counter()
        question = terms(issue)
        for source in shown:
            if self.symbols[source].kind not in ('method', 'function') or not (self.repo.calls[source] & allowed):
                continue
            window = self.window(source)
            for node in body_nodes(self.node(source)):
                if not isinstance(node, ast.Call) or node.lineno not in window or node.end_lineno not in window:
                    continue
                name = dotted(node.func)
                if not name or (target := self.repo.resolve(self.symbols[source], name)) not in allowed:
                    continue
                linked[target] += 1
                args = self.node(target).args
                named = {arg.arg for arg in [*args.args, *args.kwonlyargs]}
                for arg in node.keywords:
                    if arg.arg in named:
                        bound[target] += 1 + bool(terms(arg.arg) & question)
        positions = {sid: i for i, sid in enumerate(eligible)}
        return [sorted(scores, key=lambda sid: (-scores[sid], positions[sid])) for scores in (linked, bound)]

    def skeleton(self, sid, issue_terms, issue_cues):
        sym = self.symbols[sid]
        if sym.kind not in ('method', 'function'):
            return None
        definition = self.node(sid)
        window = self.window(sid)
        first_body = definition.body[0].lineno
        signature = set(range(sym.start, min(first_body, window.stop))) or {sym.start}
        room = max(0, SKELETON_LINES - len(signature))
        cues = Counter()
        for node in body_nodes(definition):
            if not isinstance(node, STRUCTURE):
                continue
            first = getattr(node, 'lineno', None)
            if first is None or first < first_body or first >= window.stop:
                continue
            # For a compound statement its header, rather than every child line, is structural.
            end = first if hasattr(node, 'body') or isinstance(node, ast.Match) else node.end_lineno
            score = 1 + sum(isinstance(node, kinds) and bool(anchors & issue_cues) for kinds, anchors in TYPE_CUES)
            for line in range(first, min(end, window.stop - 1) + 1):
                cues[line] = max(cues[line], score)
        candidates = [line for line in window if line >= first_body and line <= sym.end and line not in signature]
        prefix = sorted(signature | set(candidates[:room]))
        static = sorted(signature | set(sorted(candidates, key=lambda line: (-(line in cues), line))[:room]))
        relevance = {line: len(terms(self.text(sid, [line])) & issue_terms) for line in candidates}
        focused = sorted(signature | set(sorted(candidates, key=lambda line: (-relevance[line], -cues[line], line))[:room]))
        return prefix, static, focused


class SkeletonView:
    def __init__(self, sources, selected):
        self.sources = sources
        self.symbols = sources.symbols
        self.selected = selected

    def source_window(self, sid):
        if sid not in self.selected:
            return self.sources.repo.source_window(sid)
        previous = None
        output = []
        for line in self.selected[sid]:
            if previous is not None and line != previous + 1:
                output.append('[… omitted lines …]')
            output.append(f'{line} | {self.sources.text(sid, [line])}')
            previous = line
        return '\n'.join(output)


def requirements(route, issue):
    """Use frozen planner hypotheses as proxies for distinct inspection requirements."""
    parts = [title_of(issue), *[part for part in array(route.get('hypotheses')) if isinstance(part, str)]]
    unique = []
    for part in map(terms, parts):
        if part and all(len(part & seen) / len(part | seen) < 0.75 for seen in unique):
            unique.append(part)
    return unique


class Allocation:
    def __init__(self, sources, question, route, sids):
        self.requirements = requirements(route, question)
        self.docs = {sid: terms(sources.repo.source_window(sid)) | terms(sources.symbols[sid].name) for sid in sids}
        docfreq = Counter(term for tokens in self.docs.values() for term in tokens)
        self.weights = {term: math.log1p((len(self.docs) + 1) / (docfreq[term] + 1))
                        for need in self.requirements for term in need if docfreq[term]}
        self.requirements = [need & self.weights.keys() for need in self.requirements]
        self.requirements = [need for need in self.requirements if need]
        self.needs = {sid: tuple(self.score(tokens, need) for need in self.requirements)
                      for sid, tokens in self.docs.items()}

    def score(self, tokens, need):
        return sum(self.weights[token] for token in sorted(need & tokens)) / sum(self.weights[token] for token in sorted(need))

    def covered(self, sids):
        return [max((self.needs[sid][i] for sid in sids), default=0.0) for i in range(len(self.requirements))]

    def ranked(self, candidates, seen, strategy):
        priority = {sid: index for index, sid in enumerate(candidates)}
        covered = self.covered(seen)
        picked = []
        for _ in range(min(EXTRA, len(candidates))):
            def score(sid):
                relevance = sum(self.needs[sid])
                if strategy == 'pooled':
                    return relevance, -priority[sid]
                gains = sum(max(0.0, value - old) * (1 - old) for value, old in zip(self.needs[sid], covered))
                return gains, relevance, -priority[sid]

            best = max((sid for sid in candidates if sid not in picked), key=score)
            picked.append(best)
            if strategy == 'adaptive':
                covered = [max(old, value) for old, value in zip(covered, self.needs[best])]
        return picked
