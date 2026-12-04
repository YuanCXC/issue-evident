"""Freeze optional source menus, run S3 once per task, and score requested source."""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sqlite3
import statistics
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load("s173", "2026-12-03-s3-evidence-preserving-expansion.py")
R = load("r171", "2026-12-03-s3-issue-effect-excerpts-run.py")
S162, S163, S140, S153, S155 = P.S162, P.S163, P.S140, P.S153, P.S155
E173 = S162.RUNS / "173-s3-evidence-preserving-expansion/20261203T215929-offline"
E174 = S162.RUNS / "174-s3-on-demand-receiver/20261204T111600-offline"
DEMO = "django__django-14580"
SOURCE_CAP = 800
SEED = 17620261204
DRAWS = 10000
EXPERIMENT = "176-s3-optional-source-request"
INSTRUCTION = (
    "根据 issue 和候选源码，按最可能需要修改的顺序选出恰好 10 个函数。逐字复制候选 ID。"
    "先选 10 个函数，再判断是否需要读其他实现。仅当某个已选函数所在文件的查阅菜单中，"
    "有别的函数值得补读其源码来判断责任时，将该文件的 FILE_ ID 放在 read_file。"
    "当前证据足够或菜单没有合适文件时，将 read_file 写为 null。"
    "返回一个 JSON 对象。locations 是 10 个不同 LOC_ ID 的数组，read_file 是一个 FILE_ ID 或 null。\n"
    "候选卡字段依次为 ID、路径、限定名、原行区间、原源码。菜单条目依次为文件 ID、路径、可补读的函数签名。\n"
)


def keys(values):
    return {tuple(k) for k in values}


def code_tokens(cards, meter):
    return meter.count("\n\n".join(c["source"] for c in cards))


def case(iid, old, rank, issue, source, iface, meter):
    listed = P.S125.present(old, iid)
    mapping = {iface["encoding"][str(c["id"])]: [c["path"], c["qname"]] for c in listed}
    visible = keys(mapping.values())
    allowed = {path for path, _ in visible}
    files = defaultdict(list)
    parsed = {path: P.S171.find_functions(text) for path, text in source.items() if text is not None}
    for row in rank["next"]:
        key = tuple(row["key"])
        path, qname = key[:2]
        fn = parsed.get(path, {}).get(key[2:])
        if path not in allowed or key[:2] in visible or fn is None:
            continue
        _, options, sig = P.excerpts(fn, source[path], key, None, meter)
        if not options:
            continue
        chosen = min(options, key=lambda o: (o["cost"], -o["statements"]))
        card = {"key": key[:2], "rank": row["rank"], "signature": sig.removeprefix("def ").removesuffix(":"),
                "source": chosen["text"], "qname": qname}
        proposed = [*files[path], card]
        cost = code_tokens(proposed, meter)
        if cost <= SOURCE_CAP:
            files[path].append({**card, "prefix_tokens": cost})
            visible.add(key[:2])
    menu = {}
    for path, cards in files.items():
        if cards:
            label = P.tag(len(menu) + 1).replace("LOC_", "FILE_", 1)
            menu[label] = {"path": path, "cards": cards, "tokens": cards[-1]["prefix_tokens"]}
    simplified = [[label, row["path"], [[c["qname"], c["signature"]] for c in row["cards"]]]
                  for label, row in menu.items()]
    old_cards = [[label, c["path"], c["qname"], c["lines"], c["source"]] for label, c in zip(mapping, listed)]
    prompt = INSTRUCTION + P.compact({"issue": issue, "candidates": old_cards, "read_menu": simplified})
    no_menu = INSTRUCTION + P.compact({"issue": issue, "candidates": old_cards, "read_menu": []})
    return {"iid": iid, "keys": mapping, "menu": menu, "prompt": prompt,
            "prompt_tokens": meter.prompt(prompt), "menu_tokens": meter.prompt(prompt) - meter.prompt(no_menu)}


def prepare(out, tokenizer):
    out.mkdir(parents=True, exist_ok=True)
    all_ids = S162.jload(E174 / "sample.json")["ids"]
    ids = [i for i in all_ids if i != DEMO]
    assert len(ids) == 298
    rank, rank_freeze = S162.frozen_stage(E173, "ranking", all_ids)
    evidence, evfreeze = S162.frozen_stage(E174, "evidence", all_ids)
    ordinary = S153.indexed(P.ORDINARY)
    issues = S153.load_issues(ids)
    iface = S162.jload(P.INTERFACE)
    config = iface["request_config"]
    assert config["model"] == P.S125.MODEL and config["system"] == R.R165.P.SYSTEM
    assert config["max_tokens"] == R.R165.P.MAX_OUTPUT
    meter = P.S171.Meter(tokenizer, config["system"])
    plan = {"ids": ids, "experiment": EXPERIMENT, "request_config": config, "source_cap": SOURCE_CAP,
            "random_seed": SEED, "random_draws": DRAWS, "third_calls": 0,
            "ranking_sha256": rank_freeze["rows_sha256"], "window_sha256": evfreeze["rows_sha256"],
            "125_candidates_sha256": S153.text_hash(P.ORDINARY), "interface_sha256": S153.text_hash(P.INTERFACE),
            "runner_sha256": S153.text_hash(Path(__file__))}
    S153.freeze_file(out / "sample.json", plan)
    path = out / "preflight/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    start = time.monotonic()
    with closing(sqlite3.connect(S140.P1.DB, uri=True)) as db:
        for n, iid in enumerate(ids, 1):
            file = S163.artifact(out, "preflight", iid)
            if iid in done:
                assert S155.digest(file) == done[iid]["packet_sha256"]
                continue
            history = ordinary[iid]["cand"]["B"]
            reference = rank[iid]
            assert reference["verified"] and reference["snapshot_id"] == evidence[iid]["snapshot_id"]
            assert reference["original20"] == [[x["path"], x["qname"], x["start"], x["end"]] for x in history]
            files = {x["path"] for x in history}
            text = S163.sources_for(db, reference["snapshot_id"], sorted(files))
            packet = case(iid, history, reference, issues[iid], text, iface, meter)
            sha = S163.write_packet(file, packet)
            S140.append(path, {"iid": iid, "packet_sha256": sha, "prompt_tokens": packet["prompt_tokens"],
                               "menu_tokens": packet["menu_tokens"], "files": len(packet["menu"]),
                               "functions": sum(len(r["cards"]) for r in packet["menu"].values())})
            S153.progress("menus", n, len(ids), iid, start)
    rows = S153.indexed(path)
    assert set(rows) == set(ids)
    freeze = {"tasks": len(ids), "rows_sha256": S153.text_hash(path), "sample_sha256": S153.text_hash(out / "sample.json"),
              "menu_tasks": sum(bool(r["files"]) for r in rows.values()), "files": sum(r["files"] for r in rows.values()),
              "functions": sum(r["functions"] for r in rows.values()), "prompt_tokens": sum(r["prompt_tokens"] for r in rows.values()),
              "menu_tokens": sum(r["menu_tokens"] for r in rows.values()),
              "menu_tokens_median": statistics.median(r["menu_tokens"] for r in rows.values())}
    S153.freeze_file(path.with_name("freeze.json"), freeze)
    print(json.dumps(freeze, indent=2), flush=True)


def decode(text, packet):
    try:
        obj = json.loads(text, object_pairs_hook=R.S168.S166.ObjectPairs)
    except (ValueError, TypeError):
        obj = None
    if not isinstance(obj, R.S168.S166.ObjectPairs):
        return [None] * 10, {"invalid_envelope": 1}, None, "invalid_response"
    locations = [v for k, v in obj if k == "locations"]
    if len(locations) != 1 or type(locations[0]) is not list:
        return [None] * 10, {"invalid_envelope": 1}, None, "invalid_response"
    slots, _, errors = R.S168.decode(json.dumps({"locations": locations[0]}), set(packet["keys"]))
    if any(k not in {"locations", "read_file"} for k, _ in obj):
        errors["unexpected_field"] = 1
    read = [v for k, v in obj if k == "read_file"]
    if len(read) > 1:
        return slots, errors, None, "ambiguous_field"
    pick = read[0] if read else None
    if pick in (None, ""):
        return slots, errors, pick, "no_request"
    if type(pick) is not str or pick not in packet["menu"]:
        return slots, errors, pick, "invalid_file_id"
    spec = packet["menu"][pick]
    paths = {packet["keys"][k][0] for k in slots if k is not None}
    if spec["path"] not in paths:
        return slots, errors, pick, "file_not_selected"
    return slots, errors, pick, "accepted" if spec["cards"] else "no_new_source"


def artifact(preflight, inputs, iid):
    file = S163.artifact(preflight, "preflight", iid)
    assert S155.digest(file) == inputs[iid]["packet_sha256"]
    return S163.load_packet(file)


def run(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    inputs, freeze = S162.frozen_stage(preflight, "preflight", ids)
    assert freeze["sample_sha256"] == S153.text_hash(preflight / "sample.json")
    out.mkdir(parents=True, exist_ok=True)
    R.R165.P.CAP = freeze["prompt_tokens"] + len(ids) * plan["request_config"]["max_tokens"]
    manifest = {"ids": ids, "request_config": plan["request_config"], "max_requests": len(ids), "third_calls": 0,
                "preflight_rows_sha256": freeze["rows_sha256"], "max_workers": R.R165.WORKERS,
                "reserved_tokens": R.R165.P.CAP, "runner_sha256": S153.text_hash(Path(__file__))}
    S153.freeze_file(out / "sample.json", manifest)
    path = out / "responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, ids)
    client = R.R165.Client(out)
    # A started request without a terminal event might have reached the service.
    started_file = out / "started.jsonl"
    started_requests = {r["iid"] for r in S153.jsonl(started_file)} if started_file.exists() else set()
    existing = {i for i, arm in client.by_pair if arm == "menu"}
    interrupted = started_requests - existing
    started = time.monotonic()

    def one(iid):
        packet = artifact(preflight, inputs, iid)
        if iid in interrupted:
            e = {"status": "outcome_unknown", "request_id": f"{iid}:menu:1"}
        else:
            e = client.once(iid, "menu", packet["prompt"], packet["prompt_tokens"])
            if e["status"] == "ok":
                assert e["prompt_tokens"] == packet["prompt_tokens"], iid
        slots, errors, pick, decision = decode(e.get("text", ""), packet)
        if e["status"] != "ok":
            errors, decision = {"request_error": 1}, "request_error"
        functions = [packet["keys"][k] if k is not None else None for k in slots]
        spec = packet["menu"][pick] if decision == "accepted" else None
        return {"iid": iid, "status": e["status"], "request_id": e["request_id"], "finish_reason": e.get("finish_reason"),
                "prompt_tokens": e.get("prompt_tokens"), "completion_tokens": e.get("completion_tokens"),
                "locations": slots, "functions": functions, "errors": errors, "request_id_raw": pick,
                "decision": decision, "read_path": spec["path"] if spec else None,
                "read_tokens": spec["tokens"] if spec else 0, "read_keys": [c["key"] for c in spec["cards"]] if spec else []}

    try:
        with ThreadPoolExecutor(max_workers=R.R165.WORKERS) as pool:
            futures = [pool.submit(one, iid) for iid in ids if iid not in done]
            for n, future in enumerate(as_completed(futures), len(done) + 1):
                row = future.result()
                S140.append(path, row)
                S153.progress("menus-s3", n, len(ids), row["iid"], started)
    finally:
        client.close()
    rows = S153.indexed(path)
    assert set(rows) == set(ids)
    assert len(client.by_pair) + len(interrupted) == len(ids)
    S153.freeze_file(path.with_name("freeze.json"), {"tasks": len(rows), "rows_sha256": S153.text_hash(path),
                     "requests": len(ids), "requests_sha256": S153.text_hash(out / "requests.jsonl"),
                     "preflight_rows_sha256": freeze["rows_sha256"], "interrupted": sorted(interrupted), "third_calls": 0})


def random_options(options, budgets, seed):
    """Sample tasks uniformly from feasible remaining tasks, then one feasible file."""
    if not budgets:
        return [{"targets": 0, "target_tasks": 0, "tokens": 0} for _ in range(DRAWS)]
    limits = sorted(budgets)
    groups = [(min(o[0][0] for o in files), iid) for iid, files in options.items() if files]
    groups.sort()
    # Each file holds its non-empty source prefixes and the gold count at that prefix.
    feasible = {}
    for budget in set(limits):
        feasible[budget] = {}
        for _, iid in groups:
            picked = []
            for prefix in options[iid]:
                n = bisect_right(prefix, (budget, float("inf")))
                if n:
                    picked.append(prefix[n - 1])
            if picked:
                feasible[budget][iid] = picked
    rng = random.Random(seed)
    results = []
    for _ in range(DRAWS):
        available = []
        index = hits = tasks = tokens = 0
        for budget in limits:
            while index < len(groups) and groups[index][0] <= budget:
                available.append(groups[index][1])
                index += 1
            slot = rng.randrange(len(available))
            iid = available[slot]
            available[slot] = available[-1]
            available.pop()
            cost, targets = rng.choice(feasible[budget][iid])
            hits += targets
            tasks += bool(targets)
            tokens += cost
        results.append({"targets": hits, "target_tasks": tasks, "tokens": tokens})
    return results


def distribution(draws, actual, limit):
    values = {}
    for key in ("targets", "target_tasks", "tokens"):
        arr = sorted(d[key] for d in draws)
        assert arr[-1] <= limit or key != "tokens"
        values[key] = {"mean": statistics.mean(arr), "p025": arr[int((len(arr) - 1) * 0.025)],
                       "p975": arr[int((len(arr) - 1) * 0.975)]}
    values["at_least_actual"] = (1 + sum(d["targets"] >= actual for d in draws)) / (len(draws) + 1)
    values["allocated_tokens"] = limit
    return values


def score(preflight, out):
    plan = S162.jload(preflight / "sample.json")
    ids = plan["ids"]
    inputs, pre = S162.frozen_stage(preflight, "preflight", ids)
    results, fr = S162.frozen_stage(out, "responses", ids)
    assert fr["preflight_rows_sha256"] == pre["rows_sha256"]
    assert fr["requests_sha256"] == S153.text_hash(out / "requests.jsonl")
    history_file = S162.REF125 / "rows.jsonl"
    history = S153.indexed(history_file)
    old_requests = {r["iid"]: r for r in S153.jsonl(S162.REF125 / "requests.jsonl") if r["stage"] == "B" and r["status"] == "ok"}
    gold = S162.R159.frozen_gold(S162.REF159)
    graph = S153.indexed(E174 / "evidence/rows.jsonl")
    values = []
    random_pool = {}
    accepted = []
    path = out / "rows.jsonl"
    done = S153.clean_stage(path, ids)
    for iid in ids:
        p = artifact(preflight, inputs, iid)
        row = results[iid]
        targets = {k for k in keys(gold[iid]["targets"]) if k[0] in graph[iid]["window"]}
        old = keys(history[iid]["arms"]["B"]["final"])
        selected = keys(k for k in row["functions"] if k is not None)
        hits = targets & selected
        old_hits = targets & old
        missed = targets - selected
        paths = {k[0] for k in selected}
        eligible = {label: v for label, v in p["menu"].items() if v["path"] in paths}
        menu_targets = {}
        options = []
        for label, spec in eligible.items():
            count = 0
            prefixes = []
            covered = []
            for card in spec["cards"]:
                key = tuple(card["key"])
                if key in missed:
                    count += 1
                    covered.append(key)
                prefixes.append((card["prefix_tokens"], count))
            assert prefixes == sorted(prefixes)
            options.append(prefixes)
            menu_targets[label] = sorted(covered)
        random_pool[iid] = options
        picked_targets = sorted(keys(row["read_keys"]) & missed)
        if row["decision"] == "accepted":
            assert row["request_id_raw"] in menu_targets and picked_targets == menu_targets[row["request_id_raw"]]
            accepted.append(row["read_tokens"])
        record = {**row, "targets": sorted(targets), "125_B_hits": sorted(old_hits), "hits": sorted(hits),
                  "gains_125": sorted(hits - old_hits), "losses_125": sorted(old_hits - hits),
                  "eligible_files": list(eligible), "eligible_targets": menu_targets,
                  "requested_targets": picked_targets, "menu_tokens": inputs[iid]["menu_tokens"]}
        record = json.loads(json.dumps(record))
        if iid in done:
            assert done[iid] == record
        else:
            S140.append(path, record)
        values.append(record)
    targets = sum(len(r["targets"]) for r in values)
    requested = sum(len(r["requested_targets"]) for r in values)
    decisions = Counter(r["decision"] for r in values)
    report = {"tasks": len(ids), "requests": fr["requests"], "third_calls": 0, "issue_executions": 0,
              "targets": targets, "125_B_hits": sum(len(r["125_B_hits"]) for r in values),
              "hits": sum(len(r["hits"]) for r in values), "gains_125": sum(len(r["gains_125"]) for r in values),
              "losses_125": sum(len(r["losses_125"]) for r in values),
              "125_B_tokens": sum(old_requests[i]["prompt_tokens"] + old_requests[i]["completion_tokens"] for i in ids),
              "input_tokens": sum(r["prompt_tokens"] or 0 for r in values),
              "output_tokens": sum(r["completion_tokens"] or 0 for r in values),
              "valid_ten": sum(not r["errors"] for r in values), "statuses": dict(Counter(r["status"] for r in values)),
              "errors": dict(sum((Counter(r["errors"]) for r in values), Counter())),
              "decisions": dict(decisions), "eligible_tasks": sum(bool(v) for v in random_pool.values()),
              "eligible_target_tasks": sum(any(r["eligible_targets"].values()) for r in values),
              "eligible_targets": sum(len({tuple(k) for f in r["eligible_targets"].values() for k in f}) for r in values),
              "read_tokens": sum(accepted), "requested_targets": requested,
              "requested_target_tasks": sum(bool(r["requested_targets"]) for r in values),
              "menu_tokens": pre["menu_tokens"], "menu_tokens_median": pre["menu_tokens_median"],
              "random_seed": SEED, "random_draws": DRAWS, "rows_sha256": S153.text_hash(path),
              "gold_sha256": S153.text_hash(S162.REF159 / "gold/rows.jsonl")}
    random_frozen = {}
    for label, budgets in (("same_file_cap", [SOURCE_CAP] * len(accepted)), ("same_realized_caps", accepted)):
        draws = random_options(random_pool, budgets, SEED)
        random_frozen[label] = draws
        report[label] = distribution(draws, requested, sum(budgets))
    random_path = out / "random_draws.json.gz"
    if not random_path.exists():
        S163.write_packet(random_path, random_frozen)
    else:
        assert S163.load_packet(random_path) == random_frozen
    report["random_sha256"] = S155.digest(random_path)
    S153.freeze_file(out / "summary.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("prepare", "run", "score"))
    p.add_argument("--preflight", required=True, type=Path)
    p.add_argument("--outdir", type=Path)
    p.add_argument("--tokenizer", type=Path)
    a = p.parse_args()
    S162.memguard.watch()
    if a.stage == "prepare":
        prepare(a.preflight, a.tokenizer)
    elif a.stage == "run":
        run(a.preflight, a.outdir)
        score(a.preflight, a.outdir)
    else:
        score(a.preflight, a.outdir)


if __name__ == "__main__":
    main()
