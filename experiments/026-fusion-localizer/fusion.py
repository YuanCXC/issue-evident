"""Whole-repository candidates and budgeted CuraLoc evidence scheduling."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from curaloc import ACTIONS, ROLES, InvalidOutput, evidence_order, final_prompt
from pool import BM25, _is_test_path, rrf, tokenize_text


FUNCTIONS = {"function", "method"}
POOL_SIZE = 60
READS = 6
ARMS = ("route", "global", "fixed", "gated")
PATH = re.compile(r"(?<![\w./\\-])(?:[\w.-]+[/\\])*[\w.-]+\.py\b")
NAME = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\b")
INLINE = re.compile(r"`([^`\n]+)`")
EXCEPTION = re.compile(r"\b[A-Za-z_]\w*(?:Error|Exception|Warning)\b")


def source_function(symbol):
    return symbol.kind in FUNCTIONS and not _is_test_path(symbol.path)


def retrieve(repo, issue):
    by_name = defaultdict(list)
    by_path = defaultdict(list)
    documents = {}
    lines = {}
    for sid, sym in repo.symbols.items():
        if not source_function(sym):
            continue
        if sym.path not in lines:
            lines[sym.path] = repo.source[sym.path].splitlines()
        body = "\n".join(lines[sym.path][sym.start - 1:sym.end])
        documents[sid] = Counter(tokenize_text(sym.name) * 2 + tokenize_text(body))
        by_path[sym.path].append(sid)
        parts = sym.name.split(".")
        for offset in range(len(parts)):
            by_name[".".join(parts[offset:])].append(sid)

    sids = list(documents)
    bm25 = BM25(documents.values(), [sum(doc.values()) for doc in documents.values()])

    def query(text):
        scores = bm25.score_query(tokenize_text(text))
        matches = [(sid, score) for sid, score in zip(sids, scores) if score > 0]
        matches.sort(key=lambda item: (-round(item[1], 10), item[0]))
        return [sid for sid, _ in matches[:POOL_SIZE]]

    plain = query(issue)
    position = {sid: rank for rank, sid in enumerate(plain)}
    path_hits = set()
    for cue in {path.replace("\\", "/").removeprefix("./") for path in PATH.findall(issue)}:
        paths = [cue] if cue in by_path else [path for path in by_path if path.endswith("/" + cue)]
        if len(paths) == 1:
            path_hits.update(by_path[paths[0]])

    without_paths = PATH.sub(" ", issue)
    names = {name for name in NAME.findall(without_paths) if "." in name or "_" in name}
    names.update(name for fragment in INLINE.findall(without_paths) for name in NAME.findall(fragment))
    name_hits = {by_name[name][0] for name in names if len(by_name.get(name, ())) == 1}

    def ordered(hits):
        return sorted(hits, key=lambda sid: (position.get(sid, POOL_SIZE), sid))[:POOL_SIZE]

    exceptions = query(" ".join(sorted(set(EXCEPTION.findall(issue)))))
    ranked = rrf([plain, ordered(name_hits), ordered(path_hits), exceptions])[:POOL_SIZE]
    return ranked, plain, name_hits, path_hits


def make_plan_prompt(repo, issue, candidates, fits):
    header = (
        "Plan one batch of Python source inspection. Identify functions responsible for the required change. "
        f"Use roles {', '.join(ROLES)} and actions {', '.join(ACTIONS)}. Give 5–8 ordered starts "
        "(or fewer if there are fewer candidates) and 2–4 hypotheses. Select only listed IDs. Return JSON: "
        '{"assessments":[{"sid":1,"score":0.9,"role":"behavior_definer","reason":"..."}],'
        '"starts":[{"sid":1,"action":"follow_calls","hypothesis":"..."}],"hypotheses":["..."]}.\n\n'
        f"Issue:\n{issue}\n\nGlobal function candidates:"
    )
    allowed = set(candidates)
    included = []
    for sid in candidates:
        sym = repo.symbols[sid]
        links = repo.connected(sid) & allowed
        block = (f"\nSID {sid} {sym.path}::{sym.name}{sym.signature} "
                 f"{repo.graph_role(sid, 8)} related={sorted(links)[:5]}")
        if not fits(header + block):
            break
        header += block
        included.append(sid)
    if not included:
        raise InvalidOutput("No complete planning capsule fits")
    return header, included


def schedule(repo, issue, route, admitted, retrieval, fits):
    ranked, plain, name_hits, path_hits = retrieval
    ordered, starts, assessments = evidence_order(repo, route, admitted)
    pool = set(admitted)
    lexical = [sid for sid in ranked if sid in pool]
    route_order = list(dict.fromkeys([*ordered, *lexical]))
    global_order = list(dict.fromkeys([ordered[0], *lexical, *ordered]))

    def pack(order):
        return final_prompt(issue, repo, route, order[:READS], starts, assessments, fits)

    outputs = {"route": pack(route_order), "global": pack(global_order)}
    outputs["fixed"] = outputs["gated"] = outputs["route"]
    shown = outputs["route"][1]
    seen = set()
    repeats = []
    for index, sid in enumerate(shown):
        path = repo.symbols[sid].path
        if path in seen:
            repeats.append(index)
        seen.add(path)

    audit = {"eligible": False, "applied": False, "reason": "no_repeated_file"}
    if not repeats:
        return outputs, audit
    challenger = next((sid for sid in lexical if repo.symbols[sid].path not in seen), None)
    if challenger is None:
        return outputs, {**audit, "reason": "no_new_file"}
    victim = shown[repeats[-1]]
    replacement = shown.copy()
    replacement[repeats[-1]] = challenger
    challenger_pack = pack(replacement)
    audit.update(victim=victim, challenger=challenger, name_match=challenger in name_hits,
                 path_match=challenger in path_hits, whole_issue_match=challenger in plain)
    if challenger_pack[1] != replacement:
        return outputs, {**audit, "reason": "would_truncate"}
    outputs["fixed"] = challenger_pack
    audit["eligible"] = True
    if audit["whole_issue_match"] and (audit["name_match"] or audit["path_match"]):
        outputs["gated"] = challenger_pack
        audit.update(applied=True, reason="corroborated")
    else:
        audit["reason"] = "weak_cue"
    return outputs, audit
