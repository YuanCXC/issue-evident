"""Generate, freeze and score source-only handoff hypotheses."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import inspect
import time
import warnings
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s156", ROOT / "scripts/2026-12-01-s3-missing-transfer.py")
S156 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S156)
S155, S154, S153, S146, S140 = S156.S155, S156.S154, S156.S153, S156.S146, S156.S140
memguard = S156.memguard
EXPERIMENT = "157-s3-source-handoffs"
COHORT = S154.S142.RUNS / "156-s3-missing-transfer/20261201T201500-offline/sample.json"
MAX_RECORDS = 10
MAX_SOURCE = 2000
METADATA = S156.METADATA | {"__doc__", "__module__"}


def signature(fn):
    P = inspect.Parameter
    args = fn.args
    ordered = args.posonlyargs + args.args
    defaults = [P.empty] * (len(ordered) - len(args.defaults)) + args.defaults
    params = [P(arg.arg, P.POSITIONAL_ONLY if i < len(args.posonlyargs) else P.POSITIONAL_OR_KEYWORD,
                default=default) for i, (arg, default) in enumerate(zip(ordered, defaults))]
    if args.vararg:
        params.append(P(args.vararg.arg, P.VAR_POSITIONAL))
    params.extend(P(arg.arg, P.KEYWORD_ONLY, default=P.empty if default is None else default)
                  for arg, default in zip(args.kwonlyargs, args.kw_defaults))
    if args.kwarg:
        params.append(P(args.kwarg.arg, P.VAR_KEYWORD))
    return inspect.Signature(params)


def parameters_read(fn, sig):
    P = inspect.Parameter
    optional = {n for n, p in sig.parameters.items() if p.default is not P.empty and
                p.kind in (P.POSITIONAL_OR_KEYWORD, P.KEYWORD_ONLY)}
    optional -= S156.S147.bindings(fn.body).keys()
    result = {}
    for stmt in fn.body:
        for n in S156.lexical([stmt]):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in optional:
                result.setdefault(n.id, n)
    return {field: result[field] for field in sig.parameters if field in result}


def point_tokens(points):
    snippets = {(p["path"], p["line"], p.get("end_line"), p.get("source", p.get("signature"))) for p in points}
    return sum(len(S154.S127.m.ENCODING.encode_ordinary(text)) for _, _, _, text in snippets if text)


class SourceHandoffs(S156.Locator):
    def __init__(self, world, files):
        super().__init__(world, files)
        self.available = {i: fn for i, fn in self.source.nodes.items() if fn is not None and
                          not S140.P0._is_test_path(self.point(i)[0])}
        self.names = {fn.name for fn in self.available.values()}
        self.file_order = {path: i for i, path in enumerate(files)}
        self.lines = {p: raw.splitlines() for p, raw in self.source.source.items()}

    def bind(self, caller, call, method, sig, unknown):
        actual = {}
        proof = []
        if any(isinstance(arg, ast.Starred) for arg in call.args):
            unknown["starred_positions_unknown"] += 1
            return None
        for kw in call.keywords:
            if kw.arg is not None:
                keys, refs = {kw.arg}, []
            else:
                expanded = self.dict_keys(caller, kw.value, call.lineno)
                if expanded is None:
                    unknown["expanded_keywords_unknown"] += 1
                    return None
                keys, refs, _ = expanded
            if keys & actual.keys():
                unknown["overlapping_keyword_bindings"] += 1
                return None
            actual.update(dict.fromkeys(keys, kw.value if kw.arg is not None else None))
            proof.extend(refs)
        pos = [None, *call.args] if method else call.args
        try:
            return sig.bind(*pos, **actual).arguments, proof
        except TypeError:
            unknown["signature_binding_unknown"] += 1
            return None

    def collect(self, unknown):
        calls = []
        sigs = {}
        for caller, fn in self.available.items():
            path = self.point(caller)[0]
            aliases = self.calls.module_bindings[path]
            for call in self.fn_calls[caller]:
                target_name = S156.name(call.func)
                if not target_name:
                    continue
                if target_name.rsplit(".", 1)[-1] not in self.names:
                    candidates = aliases.get(target_name, ())
                    if not any(alias and alias.name.rsplit(".", 1)[-1] in self.names for _, alias in candidates):
                        continue
                resolution = self.call_target(caller, call)
                if resolution is None:
                    unknown["receiver_unknown"] += 1
                    continue
                callee, method, lookup = resolution
                if callee == caller or callee not in self.available:
                    continue
                if callee not in sigs:
                    sig = signature(self.available[callee])
                    sigs[callee] = sig, parameters_read(self.available[callee], sig)
                sig, reads = sigs[callee]
                bound = self.bind(caller, call, method, sig, unknown)
                if bound is None:
                    continue
                actual, expansions = bound
                calls.append({"caller": caller, "callee": callee, "call": call, "actual": actual,
                              "lookup": lookup, "expansions": expansions, "reads": reads,
                              "named_actuals": sum(sig.parameters[k].kind not in (
                                  inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD) and
                                  (not method or i != 0) for i, k in enumerate(actual))})
        return calls

    def coordinates(self, site):
        call = site["call"]
        return (self.file_order[self.point(site["caller"])[0]], call.lineno, call.col_offset)

    def call_line(self, site):
        caller = site["caller"]
        return self.line(self.point(caller)[0], site["call"], caller)

    def use_line(self, callee, expr):
        path = self.point(callee)[0]
        point = self.line(path, expr, callee)
        point["source"] = "\n".join(self.lines[path][expr.lineno-1:expr.end_lineno])
        return point

    def signature(self, callee):
        path, function = self.point(callee)
        fn = self.available[callee]
        body_start = fn.body[0].lineno
        last = max(fn.lineno, body_start - 1)
        return {"path": path, "function": function, "line": fn.lineno, "end_line": last,
                "source": "\n".join(self.lines[path][fn.lineno-1:last])}

    def field_evidence(self, calls):
        sent = {}
        for site in sorted(calls, key=self.coordinates):
            for field in site["reads"].keys() & site["actual"].keys():
                sent.setdefault((site["callee"], field), site)
        for site in calls:
            caller, callee = site["caller"], site["callee"]
            fn = self.available[caller]
            args = {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)}
            for i, (field, read) in enumerate(site["reads"].items()):
                if field in site["actual"]:
                    continue
                peer = sent.get((callee, field))
                priority = (1, -(field in args), -(peer is not None), -site["named_actuals"], *self.coordinates(site), i)
                yield priority, (site, field, read, peer)

    def make_field(self, config):
        site, field, read, peer = config
        callee, caller = site["callee"], site["caller"]
        record = {"kind": "omitted_field", "field": field, "A": self.point(callee), "B": self.point(caller),
                  "handoff": self.call_line(site), "use": self.use_line(callee, read),
                  "receiver": self.signature(callee), "binding": [*site["lookup"], *site["expansions"]]}
        if peer is not None:
            record["other_call"] = self.call_line(peer)
            record["other_binding"] = [*peer["lookup"], *peer["expansions"]]
        return record

    def origins(self, fn, path):
        local = S156.scope(fn)
        writes = S156.S147.bindings(fn.body)
        copies, partials = [], []
        for stmt in fn.body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                call = stmt.value
                if (len(call.args) == 2 and not call.keywords and
                        self.imported_as(path, S156.name(call.func), local) == "functools.update_wrapper"):
                    dest, origin = map(S156.name, call.args)
                    defns = writes.get(dest, [])
                    if (origin and len(defns) == 1 and isinstance(defns[0][0], S146.TYPES)
                            and not defns[0][0].decorator_list and defns[0][0].end_lineno < stmt.lineno):
                        copies.append((stmt, dest, origin, defns[0][0]))
            obj, value = S156.assignment(stmt)
            if (obj and len(writes.get(obj, [])) == 1 and isinstance(value, ast.Call)
                    and len(value.args) == 1 and not value.keywords and
                    self.imported_as(path, S156.name(value.func), local) == "functools.partial"):
                from_ = value.args[0]
                if isinstance(from_, ast.Call) and (nm := S156.name(from_.func)) and nm.endswith(".__get__"):
                    from_ = from_.func.value
                if S156.name(from_):
                    partials.append((stmt, obj, S156.name(from_)))
        return copies, partials

    def object_evidence(self, calls, unknown):
        by_caller = defaultdict(list)
        for site in calls:
            by_caller[site["caller"]].append(site)
        for caller, fn in self.available.items():
            path = self.point(caller)[0]
            if "update_wrapper" not in self.source.source[path]:
                continue
            copies, partials = self.origins(fn, path)
            if not copies:
                continue
            if not partials:
                unknown["metadata_other_object_unbound"] += 1
            for copy, dest, origin, definition in copies:
                for setup, obj, derived in partials:
                    if origin != derived or obj == dest:
                        continue
                    for site in by_caller[caller]:
                        call = site["call"]
                        if not any(isinstance(s, (ast.Expr, ast.Return, ast.Assign)) and s.value is call for s in fn.body):
                            continue
                        if not max(copy.end_lineno, setup.end_lineno) < call.lineno:
                            continue
                        # Keep the locally identifiable objects and source unchanged along the path.
                        if len(S156.S147.bindings(fn.body).get(origin.split(".")[0], ())) > 1:
                            continue
                        callee = site["callee"]
                        target = self.available[callee]
                        writes = S156.S147.bindings(target.body)
                        for param, actual in site["actual"].items():
                            if S156.name(actual) != obj or param in writes:
                                continue
                            for read in S156.lexical(target.body):
                                if (not isinstance(read, ast.Attribute) or not isinstance(read.ctx, ast.Load)
                                        or read.attr not in METADATA or S156.name(read.value) != param):
                                    continue
                                sig = self.signature(callee)
                                record = {"kind": "other_object", "field": read.attr, "A": self.point(callee),
                                          "B": self.point(caller), "receiver": sig, "handoff": self.call_line(site),
                                          "use": self.use_line(callee, read), "binding": [*site["lookup"], *site["expansions"],
                                              self.line(path, definition, caller), self.line(path, copy, caller),
                                              self.line(path, setup, caller)]}
                                yield (0, 0, 0, -site["named_actuals"], *self.coordinates(site), read.lineno), record

    def evaluate(self):
        unknown = Counter()
        calls = self.collect(unknown)
        fields = list(self.field_evidence(calls))
        objects = list(self.object_evidence(calls, unknown))
        options = [(p, v, True) for p, v in fields] + [(p, v, False) for p, v in objects]
        kept, pairs, spent = [], set(), 0
        for _, value, is_field in sorted(options, key=lambda x: x[0]):
            record = self.make_field(value) if is_field else value
            pair = tuple(record["A"] + record["B"])
            if pair in pairs:
                continue
            refs = [record["handoff"], record["use"], record["receiver"], *record["binding"]]
            if "other_call" in record:
                refs.extend([record["other_call"], *record["other_binding"]])
            cost = point_tokens(refs)
            if spent + cost > MAX_SOURCE:
                unknown["source_budget"] += 1
                continue
            pairs.add(pair)
            spent += cost
            kept.append({"index": len(kept)+1, "source_tokens": cost, **record})
            if len(kept) == MAX_RECORDS:
                break
        return {"evidence": kept, "source_tokens": spent, "bound_calls": len(calls),
                "source_hypotheses": {"omitted_field": len(fields), "other_object": len(objects)},
                "unknown": dict(unknown)}


def source_stage(phase, out, ids, windows):
    dest = out / phase / "rows.jsonl"
    done = S153.clean_stage(dest, ids)
    started = time.monotonic()
    for index, iid in enumerate(ids, 1):
        if iid in done:
            continue
        world = locator = None
        try:
            files = windows[iid]
            assert len(files) == 15
            world = S140.P1.P1World(iid, query_mode="single")
            locator = SourceHandoffs(world, files)
            selected = locator.evaluate()
            S140.append(dest, {"iid": iid, "snapshot_id": world.snapshot_id, "files": files,
                              "source_sha256": {p: S146.sha(world.content[p]) for p in files}, **selected})
        finally:
            if world is not None:
                world.close()
            del world, locator
            gc.collect()
        S153.progress(phase, index, len(ids), iid, started)
    rows = list(S153.clean_stage(dest, ids).values())
    assert len(rows) == len(ids)
    freeze = {"tasks": len(ids), "rows_sha256": S153.text_hash(dest), "with_evidence": sum(bool(r["evidence"]) for r in rows),
              "bound_calls": sum(r["bound_calls"] for r in rows), "kept_evidence": dict(Counter(e["kind"] for r in rows for e in r["evidence"])),
              "source_hypotheses": dict(sum((Counter(r["source_hypotheses"]) for r in rows), Counter())),
              "unknown": dict(sum((Counter(r["unknown"]) for r in rows), Counter())),
              "full_evidence_count": sum(len(r["evidence"]) == MAX_RECORDS for r in rows),
              "max_source_tokens": max(r["source_tokens"] for r in rows)}
    S153.freeze_file(dest.with_name("freeze.json"), freeze)
    print(S154.S142.dump(freeze), flush=True)


def deltas(kept, baseline, gold, evidence, issue):
    raw_picks = set(kept)
    alternatives = []
    for record in evidence:
        options = {}
        for arm in ("A", "B"):
            key = tuple(record[arm])
            selected = S156.prepend(kept, key)
            changed = set(selected) & gold
            gain, loss = changed - baseline, baseline - changed
            options[arm] = {"function": key, "already_selected": key in raw_picks,
                            "gain": sorted(gain), "loss": sorted(loss), "delta": len(gain) - len(loss),
                            "gain_unmentioned": sorted(k for k in gain if not S154.names_issue(issue, k))}
        alternatives.append({"index": record["index"], **options})
    return alternatives


def summarize_arm(alternatives, arm):
    options = [option[arm] for option in alternatives]
    return {"targets_addable": sorted({tuple(k) for option in options for k in option["gain"]}),
            "targets_displaceable": sorted({tuple(k) for option in options for k in option["loss"]}),
            "targets_addable_unmentioned": sorted({tuple(k) for option in options for k in option["gain_unmentioned"]}),
            "positive_net_upper": max([0, *(option["delta"] for option in options)])}


def score(out, ids):
    source = out / "formal/rows.jsonl"
    frozen = S155.read(source.with_name("freeze.json"))
    selected = S153.clean_stage(source, ids)
    assert set(selected) == set(ids) and frozen["rows_sha256"] == S153.text_hash(source)
    wanted = set(ids)
    prior = {r["iid"]: r for r in S153.jsonl(S153.HISTORY / "rows.jsonl") if r["iid"] in wanted}
    issues = S153.load_issues(ids)
    labels = S140.S.E.load_gold(wanted)
    bind_iids = set()
    for iid, row in selected.items():
        record = prior[iid]["arms"]["A"]
        picks = record["picks"][:10]
        tail_gold = len(picks) == 10 and picks[-1] in record["hit_ranks"]
        candidates = {tuple(h[arm]) for h in row["evidence"] for arm in ("A", "B")}
        if candidates and (tail_gold or candidates.intersection(labels[iid]["targets"])):
            bind_iids.add(iid)
    hashes = {r["iid"]: r["prompt_sha256"] for r in S153.jsonl(S153.HISTORY / "requests.jsonl")
              if r["iid"] in bind_iids and r["stage"] == "A" and r["status"] == "ok"}
    dest = out / "rows.jsonl"
    done = S153.clean_stage(dest, ids)
    print(f"score: {len(bind_iids)} cases require exact 127 shortlist reconstruction", flush=True)
    started = time.monotonic()
    for n, iid in enumerate(ids, 1):
        if iid in done:
            continue
        record = selected[iid]
        old = prior[iid]
        gold = set(labels[iid]["targets"])
        raw = old["arms"]["A"]["hits"]["10"]
        evidence = record["evidence"]
        options = []
        if iid in bind_iids:
            eligible, kept = S156.rebind_127(iid, issues[iid], record["files"], old, hashes[iid])
            assert all(tuple(h[arm]) in eligible for h in evidence for arm in ("A", "B")), iid
            baseline = set(kept) & gold
            assert len(baseline) == raw
            options = deltas(kept, baseline, gold, evidence, issues[iid])
        S140.append(dest, {"iid": iid, "evidence": len(evidence), "source_tokens": record["source_tokens"],
                          "original_hits": raw, "exact_127_rebinding": iid in bind_iids, "alternatives": options,
                          **{arm: summarize_arm(options, arm) for arm in ("A", "B")}})
        S153.progress("score", n, len(ids), iid, started)
    rows = list(S153.jsonl(dest))
    original = sum(r["original_hits"] for r in rows)
    arms = {arm: {k: sum(len(r[arm][k]) for r in rows) for k in
             ("targets_addable", "targets_displaceable", "targets_addable_unmentioned")} for arm in ("A", "B")}
    for arm in arms:
        stats = arms[arm]
        stats["upper_net_gain"] = sum(r[arm]["positive_net_upper"] for r in rows)
        stats["upper_hits"] = original + stats["upper_net_gain"]
        stats["only_addable_vs_other_arm"] = sum(len({tuple(k) for k in r[arm]["targets_addable"]} -
                                        {tuple(k) for k in r["A" if arm == "B" else "B"]["targets_addable"]}) for r in rows)
    summary = {"tasks": len(rows), "model_calls": 0, "issue_executions": 0, "original_hits": original,
               "with_evidence": sum(r["evidence"] > 0 for r in rows), "evidence_records": sum(r["evidence"] for r in rows),
               "exactly_rebound": len(bind_iids), "arms": arms,
               "gates": {"B_upper_over_A": arms["B"]["upper_hits"] > arms["A"]["upper_hits"],
                         "B_upper_over_127": arms["B"]["upper_hits"] > original,
                         "cases_with_unmentioned_gain": [r["iid"] for r in rows if r["B"]["targets_addable_unmentioned"]]}}
    S153.freeze_file(out / "summary.json", summary)
    print(S154.S142.dump(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("development", "formal", "score"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    cohort = S155.read(COHORT)
    windows = S155.original_windows()
    for iid in (*cohort["development"], *cohort["formal"]):
        assert S146.sha(S154.json.dumps(windows[iid])) == cohort["window_sha256"][iid]
    S153.freeze_file(out / "sample.json", {"cohort_sha256": S153.text_hash(COHORT),
                      "development": cohort["development"], "formal": cohort["formal"]})
    if args.phase != "development":
        rules = [Path(__file__), ROOT / "experiments" / EXPERIMENT / "README.md",
                 ROOT / "scripts/2026-12-01-s3-missing-transfer.py", ROOT / "scripts/2026-11-30-s3-decision-dependencies.py"]
        S153.freeze_file(out / "rules.json", {"sha256": {p.resolve().relative_to(ROOT).as_posix(): S153.text_hash(p) for p in rules}})
    if args.phase == "score":
        score(out, cohort["formal"])
    else:
        source_stage(args.phase, out, cohort[args.phase], windows)


if __name__ == "__main__":
    main()
