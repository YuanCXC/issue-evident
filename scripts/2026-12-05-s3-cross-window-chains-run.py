"""Run the frozen Qwen comparisons for changed path menus, with prompt reuse."""
from __future__ import annotations

import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "cross_window_chains", Path(__file__).with_name("2026-12-05-s3-cross-window-chains.py"))
X = importlib.util.module_from_spec(spec)
spec.loader.exec_module(X)
T, S125, S162, S140, S153 = X.T, X.S125, X.S162, X.S140, X.S153
ROUTE_OUTPUT = 128
TERMINAL_OUTPUT = 1536


def setup(out):
    path = out / "prepare/rows.jsonl"
    prepared = T.indexed(path)
    freeze = S162.jload(path.with_name("freeze.json"))
    assert freeze["rows_sha256"] == S153.text_hash(path)
    assert len(prepared) == freeze["tasks"] == 299
    planned = [row for row in prepared.values() if row["model_prompts"]]
    meter = X.S171.Meter(out / "tokenizer.json.tmp", S125.SYSTEM)
    return planned, meter


def variants(packet, row, meter):
    for cfg in X.MODEL_GRID:
        depth, maximum, _ = cfg
        tag = X.name_of(cfg)
        if tag not in row["model_prompts"]:
            continue
        for arm in X.ARMS:
            menu = X.menu_for(packet, arm, depth)
            prompt = X.route_prompt(packet, menu, maximum)
            tokens = row["model_prompts"][tag][arm]
            assert tokens == meter.prompt(prompt) and tokens <= S125.INPUT_CAP
            yield cfg, arm, menu, prompt, tokens


def freeze_jobs(out, planned, meter, baseline):
    configs, route_tokens, typical_terminal = Counter(), 0, 0
    calls, terminals = 0, 0
    rows = []
    for row in planned:
        packet = X.checked_packet(out, row)
        prompts = {}
        layout = {}
        for cfg, arm, _, prompt, tokens in variants(packet, row, meter):
            tag = X.name_of(cfg)
            digest = T.digest(prompt.encode())
            prompts[digest] = tokens
            layout.setdefault(tag, {})[arm] = digest
            typical_terminal += baseline[row["iid"]]["prompt_tokens"] + cfg[2]
            terminals += 1
        for tag, arms in layout.items():
            assert arms["window"] != arms["bridge"]
            configs[tag] += 1
        calls += len(prompts)
        route_tokens += sum(prompts.values())
        rows.append({"iid": row["iid"], "layouts": layout, "route_tokens": prompts})
    plan = {"cases": len(rows), "config_cases": dict(configs), "route_requests": calls,
            "route_input_tokens": route_tokens, "max_terminal_requests": terminals,
            "terminal_input_estimate_without_reuse": typical_terminal,
            "route_output_cap": ROUTE_OUTPUT, "terminal_output_cap": TERMINAL_OUTPUT,
            "prepared_sha256": S153.text_hash(out / "prepare/rows.jsonl"),
            "script_sha256": S153.text_hash(Path(__file__)), "tasks": rows}
    S153.freeze_file(out / "model-plan.json", plan)
    print(T.compact({k: v for k, v in plan.items() if k != "tasks"}), flush=True)
    return plan


def choose(event, menu, maximum):
    values = []
    if event["status"] == "ok":
        try:
            payload = S125.json_object(event["text"])
            if isinstance(payload.get("paths"), list):
                values = payload["paths"]
        except (ValueError, TypeError, AttributeError):
            pass
    allowed = {f"P{n}": route for n, route in enumerate(menu, 1)}
    valid = list(dict.fromkeys(v for v in values if isinstance(v, str) and v in allowed))[:maximum]
    return valid or [next(iter(allowed))], allowed, not valid


def run_routes(out, planned, meter, common, gate):
    work = out / "route"
    work.mkdir(exist_ok=True)
    common.P.MAX_OUTPUT = ROUTE_OUTPUT
    common.P.CAP = 2 * (S125.INPUT_CAP + ROUTE_OUTPUT)
    client = common.Client(work)
    client.gate = gate

    def execute(row):
        packet = X.checked_packet(out, row)
        iid = row["iid"]
        arms = {}
        for cfg, arm, menu, prompt, tokens in variants(packet, row, meter):
            tag = X.name_of(cfg)
            address = "R-" + T.digest(prompt.encode())[:20]
            event = T.request(client, iid, address, prompt, tokens)
            selected, allowed, fallback = choose(event, menu, cfg[1])
            picked = [allowed[v] for v in selected]
            packed = X.pack(packet, picked, cfg[2], meter)
            arms.setdefault(tag, {})[arm] = {
                "request": event["request_id"], "status": event["status"],
                "selected_ids": selected, "selected_crossed": sum(p["crossed"] for p in picked),
                "local": int(not picked[0]["edges"]), "fallback": fallback,
                **X.compact_pack(packed, picked),
            }
        return {"iid": iid, "arms": arms}

    try:
        return T.run_tasks(common, work, planned, execute)
    finally:
        client.close()


def decode_final(event, packed):
    picked, invalid = [], 0
    decoded = False
    if event["status"] == "ok":
        try:
            picked, invalid = S125.decode(S125.json_object(event["text"]), packed["shown"])
            decoded = True
        except (ValueError, TypeError, AttributeError, KeyError):
            pass
    filled = 10 - min(10, len(picked))
    final = list(dict.fromkeys([*picked, *map(tuple, packed["order"])]))[:10]
    assert len(final) == 10 and set(final) <= set(map(tuple, packed["order"]))
    return {"final": final, "invalid": invalid, "decoded": decoded, "filled": filled,
            "status": event["status"], "request": event["request_id"]}


def run_terminal(out, planned, routes, meter, common, gate, baseline, historical):
    work = out / "terminal"
    work.mkdir(exist_ok=True)
    common.P.MAX_OUTPUT = TERMINAL_OUTPUT
    common.P.CAP = 2 * (S125.INPUT_CAP + TERMINAL_OUTPUT)
    client = common.Client(work)
    client.gate = gate

    def execute(row):
        packet = X.checked_packet(out, row)
        iid = row["iid"]
        comparisons = {}
        for cfg, arm, menu, _, _ in variants(packet, row, meter):
            tag = X.name_of(cfg)
            info = routes[iid]["arms"][tag][arm]
            chosen = [menu[int(v[1:]) - 1] for v in info["selected_ids"]]
            packed = X.pack(packet, chosen, cfg[2], meter)
            digest = T.digest(packed["prompt"].encode())
            assert digest == info["prompt_sha256"] and packed["tokens"] == info["tokens"]
            reused = digest == baseline[iid]["prompt_sha256"]
            if reused:
                old = historical[iid]["arms"]["B"]
                assert baseline[iid]["prompt_tokens"] == packed["tokens"]
                final = {"final": old["final"], "invalid": old["invalid"], "decoded": True,
                         "filled": old["filled"], "status": "ok", "request": baseline[iid]["request_id"]}
                assert set(map(tuple, final["final"])) <= set(map(tuple, packed["order"]))
            else:
                event = T.request(client, iid, "T-" + digest[:20], packed["prompt"], packed["tokens"])
                final = decode_final(event, packed)
            comparisons.setdefault(tag, {})[arm] = {
                **final, "reused_125": reused, "prompt_sha256": digest, "cards": packed["order"],
                "packed_paths": packed["paths"], "crossed": packed["crossed"],
                "source_files": sorted({r[0] for r in packed["proof"]["source"]}),
            }
        return {"iid": iid, "arms": comparisons}

    try:
        return T.run_tasks(common, work, planned, execute)
    finally:
        client.close()


def score(out, planned, outcome, routes, historical):
    revised = S162.R159.frozen_gold(S162.REF159)
    path = out / "model-score/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done = S153.clean_stage(path, list(outcome))
    summary = {X.name_of(cfg): Counter() for cfg in X.MODEL_GRID}
    for item in planned:
        iid = item["iid"]
        packet = X.checked_packet(out, item)
        assert packet["snapshot_id"] == revised[iid]["snapshot_id"]
        gold = {tuple(t) for t in revised[iid]["targets"] if t[0] in packet["files"]}
        old = gold & set(map(tuple, historical[iid]["arms"]["B"]["final"]))
        base = {X.key_of(c) for c in packet["originals"]}
        by_cfg = {}
        for tag, pair in outcome[iid]["arms"].items():
            ha, hb = (gold & set(map(tuple, pair[arm]["final"])) for arm in X.ARMS)
            a, b = (gold & set(map(tuple, pair[arm]["cards"])) for arm in X.ARMS)
            summary[tag].update(tasks=1, gold=len(gold), baseline_hits=len(old), window_cards=len(a),
                                bridge_cards=len(b), window_new_cards=len(a - base),
                                bridge_new_cards=len(b - base), added_cards=len(b - a), removed_cards=len(a - b),
                                window_hits=len(ha), bridge_hits=len(hb), gained=len(hb - ha), lost=len(ha - hb),
                                up=len(hb) > len(ha), down=len(hb) < len(ha), same=len(hb) == len(ha),
                                selected_crossed=routes[iid]["arms"][tag]["bridge"]["selected_crossed"],
                                packed_crossed=pair["bridge"]["crossed"],
                                window_fallbacks=routes[iid]["arms"][tag]["window"]["fallback"],
                                bridge_fallbacks=routes[iid]["arms"][tag]["bridge"]["fallback"],
                                window_filled=pair["window"]["filled"], bridge_filled=pair["bridge"]["filled"])
            by_cfg[tag] = {"window_hits": sorted(ha), "bridge_hits": sorted(hb), "baseline_hits": sorted(old),
                           "gained": sorted(hb - ha), "lost": sorted(ha - hb),
                           "window_cards": sorted(a), "bridge_cards": sorted(b)}
        row = {"iid": iid, "comparisons": by_cfg}
        if iid in done:
            assert json.loads(T.compact(row)) == done[iid]
        else:
            S140.append(path, row)
    usage = {}
    for phase in ("route", "terminal"):
        rows = T.rows(out / phase / "requests.jsonl")
        usage[phase] = {"requests": len(rows), "status": dict(Counter(r["status"] for r in rows)),
                        "prompt_tokens": sum(r.get("prompt_tokens") or 0 for r in rows),
                        "completion_tokens": sum(r.get("completion_tokens") or 0 for r in rows)}
    result = {"tasks": len(planned), "configs": summary, "usage": usage,
              "issue_executions": 0, "rows_sha256": S153.text_hash(path)}
    S153.freeze_file(path.with_name("summary.json"), result)
    print(json.dumps(result, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("plan", "run"))
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    X.memguard.watch(X.RSS_LIMIT)
    planned, meter = setup(args.outdir)
    baseline = T.usage(T.REF / "20261126-arms", "B")
    plan = freeze_jobs(args.outdir, planned, meter, baseline)
    if args.stage == "plan" or not plan["cases"]:
        return
    historical = T.indexed(T.REF / "20261126-arms/rows.jsonl")
    common = T.shared()
    assert common.P.SYSTEM == S125.SYSTEM and common.S125.MODEL == S125.MODEL
    gate = common.Gate()
    routes = run_routes(args.outdir, planned, meter, common, gate)
    outcome = run_terminal(args.outdir, planned, routes, meter, common, gate, baseline, historical)
    score(args.outdir, planned, outcome, routes, historical)


if __name__ == "__main__":
    main()
