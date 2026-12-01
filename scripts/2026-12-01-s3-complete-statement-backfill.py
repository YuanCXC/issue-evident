"""Replay 151 A exactly and reallocate its clipped source to complete original statements."""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s151", ROOT / "scripts/2026-12-01-s3-scope-reading-allocation.py")
S151 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S151)
S150, S149, S148, S146 = S151.S150, S151.S149, S151.S148, S151.S146
S140, S142, S143, S144, S137 = S151.S140, S151.S142, S151.S143, S151.S144, S151.S137
memguard = S151.memguard

EXPERIMENT = "152-s3-complete-statement-backfill"
DEFINITION = ROOT / "experiments" / EXPERIMENT / "README.md"
PREVIOUS = S142.RUNS / "151-s3-scope-reading-allocation/20261201T085500-arms"
ARMS = ("A", "B")
TOLERANCE_PERCENT = 2


def cohort(out):
    old = json.loads((PREVIOUS / "sample.json").read_text(encoding="utf-8"))
    _, info, hashes = S146.cohort()
    assert len(old["ids"]) == len(set(old["ids"])) == 54
    assert set(old["ids"]) == set(info) - set(old["excluded_150"])
    assert all(old["first"][iid]["prompt_sha256"] == hashes[iid] for iid in old["ids"])
    sample = {**old, "experiment": EXPERIMENT,
              "source_151_sample_sha256": S148.text_hash(PREVIOUS / "sample.json")}
    path = out / "sample.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == sample
    else:
        S143.write_json(path, sample)
    return sample, info


def original_statement(source, node):
    lo, hi = node.lineno, node.end_lineno
    start_col = source.column(lo, node.col_offset)
    end_col = source.column(hi, node.end_col_offset)
    first = source.lines[lo - 1]
    original_prefix = first[:start_col]
    indent = original_prefix if not original_prefix.strip() else first[:len(first) - len(first.lstrip())]
    if lo == hi:
        lines = [indent + first[start_col:end_col]]
    else:
        lines = [indent + first[start_col:], *source.lines[lo:hi - 1], source.lines[hi - 1][:end_col]]
    return "\n".join("  " + line for line in lines), [lo, start_col, hi, end_col]


def shortest_statement(member, source, header):
    fn = source.nodes.get((member["start"], member["end"]))
    if fn is None:
        return None
    encode = S140.m.ENCODING.encode_ordinary
    prefix = f"\n    [{member['id']}] {header}"
    initial = len(encode(prefix + "\n"))
    choices = []
    for node in fn.body:
        if isinstance(node, ast.Pass) or isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        text, span = original_statement(source, node)
        cost = len(encode(prefix + " | " + text + "\n")) - initial
        if cost > 0:
            choices.append({"vid": member["id"], "span": span, "cost": cost, "text": text,
                            "mode": type(node).__name__, "code_lines": sum(bool(s.strip()) for s in text.splitlines())})
    return min(choices, key=lambda choice: (choice["cost"], choice["span"]), default=None)


def repair(ordered, cap, render, a_est, tolerance):
    """Search attainable sums only when the ordinary refill is outside tolerance."""
    mask = (1 << (cap + 1)) - 1
    reachable = [1]
    for c in ordered:
        prior = reachable[-1]
        reachable.append(prior | ((prior << c["cost"]) & mask))
    target_bits = reachable[-1]
    while target_bits:
        total = target_bits.bit_length() - 1
        if total < max(0, cap - tolerance - 8):
            break
        target_bits ^= 1 << total
        remaining, chosen = total, []
        for c, prefix in zip(reversed(ordered), reversed(reachable[:-1])):
            if (prefix >> remaining) & 1:
                continue
            chosen.append(c)
            remaining -= c["cost"]
        assert remaining == 0
        chosen.reverse()
        text, estimate = render(chosen)
        if 0 <= a_est - estimate <= tolerance:
            return chosen, text, estimate
    return None


def pack(candidates, make_prompt, a_est, protected_est, tolerance):
    cap = a_est - protected_est
    assert cap >= 0
    selected, pending = [], []
    remaining = cap
    for c in candidates:
        if c["cost"] <= remaining:
            selected.append(c)
            remaining -= c["cost"]
        else:
            pending.append(c)
    text, estimate = make_prompt(selected)
    while estimate > a_est and selected:
        pending.insert(0, selected.pop())
        text, estimate = make_prompt(selected)
    ceiling = max(0, abs(estimate - protected_est - sum(c["cost"] for c in selected))) + 4
    for c in pending:
        if c["cost"] > a_est - estimate + ceiling:
            break
        trial, trial_est = make_prompt([*selected, c])
        if trial_est <= a_est:
            selected.append(c)
            text, estimate = trial, trial_est
    repaired = False
    if a_est - estimate > tolerance:
        result = repair(candidates, cap, make_prompt, a_est, tolerance)
        if result is not None:
            selected, text, estimate = result
            repaired = True
    return selected, text, estimate, repaired


def build_inputs(task, world, issue, original, historical_sha):
    iid = task["iid"]
    a_cap = original["a_per_function"]
    ordered, headers, _, members = S151.directory(task, set(original["kept"]))
    assert ordered == original["candidate_ids"]
    render = S151.render_with_cached_files()
    old_show, old_bodies, protected = [], {}, {}
    for vid in ordered:
        m = members[vid]
        lines, info = render(world.content[m["path"]], m["start"], m["end"], a_cap)
        if lines:
            old_bodies[vid] = {"text": "\n".join(lines)}
            old_show.append([vid, info["tok"], info["n_shown"], info["code_lines"], info["mode"], info["omitted"]])
            if info["n_shown"]:
                protected[vid] = old_bodies[vid]
    assert old_show == original["arms"]["A"]["shown"]
    a_prompt = S149.prompt_for(issue, ordered, headers, old_bodies)
    a_est = S140.m.estimate(a_prompt)
    a_hash = S144.digest(a_prompt)
    assert a_hash == historical_sha == original["arms"]["A"]["prompt_sha256"]
    assert a_est == original["arms"]["A"]["estimate"]

    base = S140.m.estimate(S149.prompt_for(issue, ordered, headers, {}))
    a_body = a_est - base
    assert a_body == original["a_body_estimate"]
    tolerance = a_body * TOLERANCE_PERCENT // 100

    def make_prompt(selected):
        additions = {c["vid"]: {"text": c["text"]} for c in selected}
        assert not (protected.keys() & additions.keys())
        text = S149.prompt_for(issue, ordered, headers, {**protected, **additions})
        return text, S140.m.estimate(text)

    _, protected_est = make_prompt([])
    candidates, files = [], {}
    for vid in ordered:
        if vid in protected:
            continue
        path = members[vid]["path"]
        if path not in files:
            files[path] = S148.SourceFile(world.content[path])
        option = shortest_statement(members[vid], files[path], headers[vid][-1])
        if option and option["cost"] <= a_est - protected_est + 8:
            candidates.append(option)
    candidates.sort(key=lambda c: c["cost"])
    added, b_prompt, b_est, repaired = pack(candidates, make_prompt, a_est, protected_est, tolerance)
    assert b_est <= a_est
    by_id = {c["vid"]: c for c in added}
    assert len(by_id) == len(added) and not (by_id.keys() & protected.keys())
    b_detail = {c[0]: c for c in old_show if c[0] in protected}
    b_detail.update({vid: [vid, c["cost"], 1, c["code_lines"], "single_complete", None]
                     for vid, c in by_id.items()})
    proof = S144.digest(S142.dump([(v, protected[v]["text"]) for v in ordered if v in protected]))
    row = {"iid": iid, "kept": original["kept"], "candidate_ids": ordered,
           "protected_ids": [v for v in ordered if v in protected], "protected_source_sha256": proof,
           "source_prompt_sha256": task["source_prompt_hash"],
           "directory_estimate": base, "A_body_estimate": a_body, "B_body_estimate": b_est - base,
           "body_gap": a_est - b_est, "tolerance": tolerance,
           "clipped_est_line_tokens": sum(x[1] for x in old_show if not x[2]),
           "reclaimed_prompt_tokens": a_est - protected_est, "eligible_additions": len(candidates),
           "repaired": repaired, "added": [[c["vid"], *c["span"], c["cost"], c["mode"]] for c in added],
           "arms": {"A": {"estimate": a_est, "shown": old_show, "prompt_sha256": a_hash},
                    "B": {"estimate": b_est, "shown": [b_detail[v] for v in ordered if v in b_detail],
                          "prompt_sha256": S144.digest(b_prompt)}}}
    return {"A": a_prompt, "B": b_prompt}, row


def prepare(sample, info, keys, out):
    preflight_151 = S148.indexed_rows(PREVIOUS / "preflight" / "rows.jsonl")
    original = {e["iid"]: e["prompt_sha256"] for batch in ("batch-1", "batch-2")
                for e in S142.rows(PREVIOUS / batch / "requests.jsonl") if e["stage"] == "A" and e["status"] == "ok"}
    assert set(preflight_151) == set(original) == set(sample["ids"])
    prior = {r["iid"]: {k: r[k] for k in ("s1_10", "extra")} for r in S142.rows(S146.S127.SOURCE)
             if r["iid"] in original}
    log = out / "preflight" / "rows.jsonl"
    previous, prepared = S148.indexed_rows(log), {}
    started = time.monotonic()
    peak = memguard.rss_mb()
    for n, iid in enumerate(sample["ids"], 1):
        terms, issue = S140.P0.issue_terms(iid)
        world = None
        try:
            world = S140.P1.P1World(iid, query_mode="single")
            task = S146.task_for_holdout(iid, world, info[iid], sample["first"][iid]["prompt_sha256"], prior[iid], terms, issue)
            assert {str(m["id"]): [b["path"], m["qname"]] for b in task["blocks"] for m in b["members"]} == keys[iid]
            prompts, row = build_inputs(task, world, issue, preflight_151[iid], original[iid])
            if iid in previous:
                assert row == previous[iid], f"Frozen row changed: {iid}"
            else:
                S140.append(log, row)
            prepared[iid] = prompts, row
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
        peak = max(peak, S151.progress("preflight", n, iid, started))
    assert set(prepared) == set(sample["ids"]) and set(previous) <= set(prepared)
    values = [r for _, r in prepared.values()]
    tracked = (Path(__file__).resolve(), DEFINITION,
               *(ROOT / "scripts" / script for script in ("2026-12-01-s3-scope-reading-allocation.py",
                   "2026-11-29-s3-executable-source.py", "2026-11-30-s3-scope-behavior-excerpts.py")))
    result = {"rows_sha256": S148.text_hash(log), "sample_sha256": S148.text_hash(out / "sample.json"),
              "rules_sha256": {p.relative_to(ROOT).as_posix(): S148.text_hash(p) for p in tracked},
              "tasks": len(values), "clipped_est_line_tokens": sum(v["clipped_est_line_tokens"] for v in values),
              "reclaimed_prompt_tokens": sum(v["reclaimed_prompt_tokens"] for v in values),
              "protected": sum(len(v["protected_ids"]) for v in values),
              "added_complete": sum(len(v["added"]) for v in values),
              "tasks_with_additions": sum(bool(v["added"]) for v in values),
              "body_estimate": {arm: sum(v[f"{arm}_body_estimate"] for v in values) for arm in ARMS},
              "max_body_gap_tokens": max(v["body_gap"] for v in values),
              "max_body_gap_percent": max(100 * v["body_gap"] / max(1, v["A_body_estimate"]) for v in values),
              "out_of_tolerance": [v["iid"] for v in values if v["body_gap"] > v["tolerance"]]}
    path = out / "preflight" / "freeze.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == result
    else:
        S143.write_json(path, result)
    print(S142.dump(result), flush=True)
    print(f"preflight elapsed={time.monotonic()-started:.1f}s sampled_peak={peak:.1f}MiB", flush=True)
    return prepared, result


def check_gate(prepared, freeze, keys, out):
    targets = S140.S.E.load_gold(set(prepared))
    detail = []
    for iid, (_, row) in prepared.items():
        gold = set(targets[iid]["targets"])
        names = keys[iid]
        missed = (gold & {tuple(k) for k in names.values()}) - S150.score_keys(row["kept"], names, gold)
        a = S150.score_keys(row["protected_ids"], names, missed)
        b = a | S150.score_keys([c[0] for c in row["added"]], names, missed)
        detail.append({"iid": iid, "missed": sorted(missed), "A_readable": sorted(a), "B_readable": sorted(b),
                       "B_gained": sorted(b - a)})
    gain = sum(len(r["B_gained"]) for r in detail)
    gate = {"missed_window": sum(len(r["missed"]) for r in detail), "newly_readable": gain,
            "readable": {arm: sum(len(r[f"{arm}_readable"]) for r in detail) for arm in ARMS},
            "tasks_gained": sum(bool(r["B_gained"]) for r in detail),
            "run_model": gain > 0 and not freeze["out_of_tolerance"], "rows": detail}
    S143.write_json(out / "gate.json", gate)
    print(S142.dump({k: v for k, v in gate.items() if k != "rows"}), flush=True)
    return gate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    memguard.watch(S140.S.RSS_LIMIT)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    sample, info = cohort(out)
    with (S150.HOLDOUT / "blind" / "rows.jsonl").open(encoding="utf-8") as stream:
        keys = {r["iid"]: r["keys"] for r in map(json.loads, stream) if r["iid"] in sample["first"]}
    assert set(keys) == set(sample["ids"])
    prepared, freeze = prepare(sample, info, keys, out)
    gate = check_gate(prepared, freeze, keys, out)
    if not args.preflight and gate["run_model"]:
        rows, events, peak = S151.run_arms(sample, prepared, keys, out)
        # The parent reporter uses the same paired scoring; bind its experiment identifier locally.
        S151.EXPERIMENT = EXPERIMENT
        S151.summarize(sample, rows, events, freeze, peak, out)


if __name__ == "__main__":
    main()
