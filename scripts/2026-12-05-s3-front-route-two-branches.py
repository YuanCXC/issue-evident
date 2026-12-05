"""Execute two front-route comparisons on the same held-out S3 tasks."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import sqlite3
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs/s3-function-locator"
INPUTS = RUNS / "162-s3-static-constraint-localization/20261202T210111-offline/inputs"
GRAPH = RUNS / "179-s3-call-graph-fill/20261204T194200-offline/preflight"
REF = RUNS / "125-multiquery-rerank"
WIDE = RUNS / "127-conditional-outcome-facts/20261126-arms"
REVISED = RUNS / "159-s3-gold-audit/20261202T111112-offline"
RANKS = RUNS / "126-four-route-rrf/20261126-arms/rows.jsonl"
PRIOR = RUNS / "181-s3-front-route-replay/20261205T003033-arms/rows.jsonl"
NAMES = ("182-s3-window-front-route", "183-s3-four-route-front-route")
TOKENIZER_SHA = "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"
RESERVATION_LIMIT = 62000
WORKERS = 3
INSTRUCTION = (
    "根据 issue、函数节点和可用调用边，为当前题选择一条函数定位流程。"
    "选择最有可能交付准确的十个待修改函数的流程。"
    "若两条流程同样能查到所需源码，选择预计终判输入用量较少的一条。"
    "函数节点只是静态预览。先判断问题涉及的实现及输入限定，再决定读哪一组。"
    "只返回 JSON 对象，route 为 CORE 或 ALT，nodes 为零至两个支持本次决定的节点编号。"
)


def shared():
    spec = importlib.util.spec_from_file_location(
        "s3_paired_client", ROOT / "scripts/2026-12-03-s3-impact-scope-run.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.S162.memguard.watch(900)
    return module


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def jsonl_bytes(rows):
    return "".join(compact(r) + "\n" for r in rows).encode()


def rows(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def indexed(path):
    values = rows(path)
    result = {r["iid"]: r for r in values}
    assert len(result) == len(values), path
    return result


def freeze(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        assert path.read_bytes() == content, path
    else:
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_bytes(content)
        temp.replace(path)


def frozen_packet(folder, iid, checks):
    data = (folder / (iid + ".json.gz")).read_bytes()
    assert digest(data) == checks[iid]["packet_sha256"]
    return json.loads(gzip.decompress(data))


def tokenizer_for(system):
    from tokenizers import Tokenizer

    for url in (
        "https://modelscope.cn/models/Qwen/Qwen3-8B/resolve/master/tokenizer.json",
        "https://huggingface.co/Qwen/Qwen3-8B/resolve/main/tokenizer.json?download=true",
    ):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                data = response.read()
        except OSError:
            continue
        if digest(data) == TOKENIZER_SHA:
            tok = Tokenizer.from_str(data.decode())
            break
    else:
        raise RuntimeError("The frozen Qwen tokenizer could not be retrieved")
    prefix = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n"
    suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    def count(text):
        return len(tok.encode(prefix + text + suffix, add_special_tokens=False).ids)

    return count


def usage(folder, stage):
    result = {}
    for row in rows(folder / "requests.jsonl"):
        if row["stage"] == stage and row["status"] == "ok":
            assert row["iid"] not in result
            result[row["iid"]] = row
    return result


def keys(cards):
    return [tuple(card) for card in cards]


def route_input(iid, issue, files, core, alt, graph, descriptions, costs, meter):
    core_set, alt_set = set(core), set(alt)
    body_keys = list(dict.fromkeys([*core, *alt]))
    paths = [keys(item["call_path"]) for item in graph if tuple(item["key"]) in alt_set - core_set]
    edges = {edge for path in paths for edge in zip(path, path[1:])}
    bridges = sorted({symbol for edge in edges for symbol in edge} - set(body_keys))
    nodes = body_keys + bridges
    node_ids = {symbol: n for n, symbol in enumerate(nodes, 1)}
    file_ids = {path: n for n, path in enumerate(files, 1)}
    route_rows = [
        ["CORE", descriptions[0], costs[0]],
        ["ALT", descriptions[1], costs[1]],
    ]
    if int(digest(iid.encode())[-1], 16) % 2:
        route_rows.reverse()
    payload = {
        "issue": issue, "routes": route_rows,
        "route_columns": ["id", "workflow", "terminal_input_tokens"],
        "files": files, "node_columns": ["id", "file_id", "symbol", "role"],
        "nodes": [
            [node_ids[s], file_ids[s[0]], s[1],
             "both" if s in core_set and s in alt_set else "core" if s in core_set
             else "alt" if s in alt_set else "bridge"] for s in nodes
        ],
    }
    with_edges = {**payload, "calls": sorted([node_ids[a], node_ids[b]] for a, b in edges)} if edges else payload
    prompts = {a: INSTRUCTION + "\n" + compact(obj) for a, obj in (("N", payload), ("G", with_edges))}
    out = {
        "iid": iid, "graph_edges": len(edges), "prompts": prompts,
        "tokens": {a: meter(p) for a, p in prompts.items()},
        "sha256": {a: digest(p.encode()) for a, p in prompts.items()},
    }
    assert (out["sha256"]["G"] == out["sha256"]["N"]) == (not edges)
    return out


def scope_cards(ordered, members, core_cards, source_map, span_lines):
    spans = {}
    for member in members.values():
        spans.setdefault(tuple(member["key"]), set()).add(tuple(member["span"]))
    core = {(row["path"], row["qname"]): row for row in core_cards}
    result = []
    ambiguous_new = 0
    for path, name in ordered:
        key = path, name
        if key in core:
            result.append(core[key])
            continue
        locations = sorted(spans[key])
        ambiguous_new += len(locations) > 1
        start, end = locations[0]
        snippet_end = min(end, start + span_lines - 1)
        result.append({"path": path, "qname": name, "start": start, "end": end,
                       "use_end": snippet_end, "src": "\n".join(source_map[path].splitlines()[start-1:snippet_end])})
    return result, ambiguous_new


def prepare(out_a, out_b, common):
    assert common.P.SYSTEM == common.S125.SYSTEM
    meter = tokenizer_for(common.P.SYSTEM)
    recent = indexed(PRIOR)
    ids = sorted(i for i, r in recent.items() if r["arms"]["G"]["route"] is None)
    assert len(ids) == 224
    restored = indexed(REVISED / "replay/rows.jsonl")
    core = indexed(REF / "20261126-candidates/candidates.jsonl")
    c_req = usage(REF / "20261126-arms", "B")
    a_req = usage(WIDE, "A")
    ranks = indexed(RANKS)
    inputs = indexed(INPUTS / "rows.jsonl")
    graph = indexed(GRAPH / "rows.jsonl")
    wide_prepare, narrow_prepare = [], []
    with sqlite3.connect(common.S125.P0.DB, uri=True) as db:
        for n, iid in enumerate(ids, 1):
            packet = frozen_packet(INPUTS, iid, inputs)
            static = frozen_packet(GRAPH, iid, graph)
            assert packet["snapshot_id"] == static["snapshot_id"] == restored[iid]["snapshot_id"]
            assert packet["files"] == static["window"] == core[iid]["files"]
            assert packet["window_order_sha256"] == restored[iid]["window_order_sha256"]
            issue, files = packet["issue"], packet["files"]
            c_cards = core[iid]["cand"]["B"]
            c_keys = [(x["path"], x["qname"]) for x in c_cards]
            assert len(c_keys) == 20
            a_keys = list(dict.fromkeys(keys(restored[iid]["picks"]["A"])))
            assert set(a_keys) <= {tuple(m["key"]) for m in packet["members"].values()}
            whole_order = [tuple(m["key"]) for _, m in sorted(packet["members"].items(), key=lambda kv: int(kv[0]))]
            repaired = list(dict.fromkeys([*a_keys, *whole_order]))[:10]
            assert len(repaired) == 10
            assert a_req[iid]["prompt_sha256"] == restored[iid]["prompt_sha256"]["A"]
            occurrences = Counter(whole_order)
            graph_paths = [r for r in static["reachable"] if all(occurrences[k] == 1 for k in keys(r["call_path"]))]
            wide_view = [tuple(x["key"]) for x in graph_paths[:20]]
            wide_data = route_input(
                iid, issue, files, c_keys, [*c_keys, *wide_view], graph_paths,
                (
                    "多查询融合取二十个函数，读取其各自开头至多十二行，终判十个函数。",
                    f"查看窗内全部 {restored[iid]['window_members']} 个函数的短源码片段，直接终判十个函数。这里只给部分节点预览。",
                ), (c_req[iid]["prompt_tokens"], a_req[iid]["prompt_tokens"]), meter,
            )
            wide_data.update(picks=repaired, repaired_seats=10-len(a_keys),
                             old_terminal_usage=a_req[iid]["prompt_tokens"] + a_req[iid]["completion_tokens"])
            wide_prepare.append(wide_data)

            order = keys(ranks[iid]["scales"]["F_W"]["top20"])
            assert len(order) == len(set(order)) == 20
            old_prompt = common.S125.build_prompt(issue, common.S125.present(c_cards, iid))
            assert digest(old_prompt.encode()) == c_req[iid]["prompt_sha256"]
            missing_files = sorted({p for p, q in order if (p, q) not in c_keys})
            sources = common.S163.sources_for(db, packet["snapshot_id"], missing_files) if missing_files else {}
            new_cards, ambiguous = scope_cards(order, packet["members"], c_cards, sources, common.S125.SNIPPET_LINES)
            shown = common.S125.present(new_cards, iid)
            terminal = common.S125.build_prompt(issue, shown)
            terminal_tokens = meter(terminal)
            assert terminal_tokens <= common.S125.INPUT_CAP
            assert sum(common.S125.m.estimate(c["source"]) - 128 for c in shown) <= common.S125.SOURCE_TOKEN_CAP
            narrow_data = route_input(
                iid, issue, files, c_keys, order, graph_paths,
                (
                    "按 issue 多个段落分别检索并融合，每个函数读取其开头至多十二行，再终判十个函数。",
                    "在文件窗内融合正文、限定名、精确符号与扩展词四路检索，每个函数读取其开头至多十二行，再终判十个函数。",
                ), (c_req[iid]["prompt_tokens"], terminal_tokens), meter,
            )
            narrow_data.update(order=order, shown=shown, terminal=terminal,
                               terminal_tokens=terminal_tokens, terminal_sha256=digest(terminal.encode()),
                               ambiguous_new_keys=ambiguous)
            narrow_prepare.append(narrow_data)
            if n == 1 or n % 50 == 0 or n == len(ids):
                print(f"prepare {n}/{len(ids)}  rss={common.S162.memguard.rss_mb():.0f}MiB", flush=True)
    for out, values in ((out_a, wide_prepare), (out_b, narrow_prepare)):
        blob = jsonl_bytes(values)
        freeze(out / "inputs.jsonl.gz", gzip.compress(blob, mtime=0))
        freeze(out / "sample.json", compact({"ids": ids, "inputs_sha256": digest(blob)}).encode() + b"\n")

    gold, core_picks = scoring_inputs(ids)
    wide_diff = informative(wide_prepare, gold, core_picks, {r["iid"]: r["picks"] for r in wide_prepare})
    four_possible = [
        r for r in narrow_prepare if gold[r["iid"]] & (set(keys(r["order"])) | set(core_picks[r["iid"]]))
    ]
    budget = {
        "cases": len(ids), "targets": sum(map(len, gold.values())),
        "wide_route": budget_routes(wide_diff), "four_route_upper": budget_routes(four_possible),
        "four_terminal": {"requests": len(narrow_prepare), "prompt_tokens": sum(r["terminal_tokens"] for r in narrow_prepare),
                          "max_input": max(r["terminal_tokens"] for r in narrow_prepare), "output_cap": 1536},
        "wide_repaired": sum(r["repaired_seats"] for r in wide_prepare),
        "four_ambiguities": sum(r["ambiguous_new_keys"] for r in narrow_prepare),
        "estimated_peak_rss_mib": round(common.S162.memguard.rss_mb()),
    }
    freeze(out_b / "budget.json", (json.dumps(budget, indent=2) + "\n").encode())
    print(json.dumps(budget, indent=2), flush=True)


def scoring_inputs(ids):
    old = indexed(REF / "20261126-arms/rows.jsonl")
    audited = {
        r["iid"]: r for r in rows(REVISED / "new/rows.jsonl") if r["experiment"] == "127"
    }
    return (
        {i: set(keys(audited[i]["targets_window"])) for i in ids},
        {i: keys(old[i]["arms"]["B"]["final"]) for i in ids},
    )


def informative(packets, gold, core, alt):
    return [
        r for r in packets
        if (gold[r["iid"]] & set(core[r["iid"]])) != (gold[r["iid"]] & set(keys(alt[r["iid"]])))
    ]


def visible_arms(r):
    return ("N", "G") if r["graph_edges"] else ("N",)


def budget_routes(packets):
    return {
        "issues": len(packets), "requests": sum(len(visible_arms(r)) for r in packets),
        "prompt_tokens": sum(r["tokens"][arm] for r in packets for arm in visible_arms(r)),
        "output_cap": 128,
    }


def read_plan(out):
    plan = json.loads((out / "sample.json").read_text(encoding="utf-8"))
    raw = gzip.decompress((out / "inputs.jsonl.gz").read_bytes())
    assert digest(raw) == plan["inputs_sha256"]
    data = [json.loads(line) for line in raw.splitlines()]
    assert [r["iid"] for r in data] == plan["ids"]
    return data


def request(client, iid, arm, text, tokens):
    event = client.once(iid, arm, text, tokens)
    status = event.get("http")
    if status in (429, 500, 502, 503, 504):
        event = client.once(iid, arm + "-retry", text, tokens)
    if event["status"] == "ok":
        assert event["prompt_tokens"] == tokens, (iid, arm, tokens, event["prompt_tokens"])
    return event


def run_tasks(common, out, tasks, execute):
    path = out / "results.jsonl"
    done = indexed(path) if path.exists() else {}
    ids = {r["iid"] for r in tasks}
    assert set(done) <= ids
    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        results = executor.map(execute, (r for r in tasks if r["iid"] not in done))
        for result in results:
            assert result["iid"] not in done
            common.S140.append(path, result)
            done[result["iid"]] = result
            n = len(done)
            if n == 1 or n % 15 == 0 or n == len(ids):
                print(f"{out.name}  {n}/{len(ids)}  rss={common.S162.memguard.rss_mb():.0f}MiB", flush=True)
    assert set(done) == ids
    return done


def run_terminals(out, data, common, gate, arm="FW"):
    common.P.MAX_OUTPUT = 1536
    common.P.CAP = sum(r["terminal_tokens"] + common.P.MAX_OUTPUT for r in data) * 2
    terminal = out / "terminal"
    terminal.mkdir(exist_ok=True)
    client = common.Client(terminal)
    client.gate = gate

    def settle(r):
        event = request(client, r["iid"], arm, r["terminal"], r["terminal_tokens"])
        picked, invalid = [], 0
        decoded = True
        try:
            assert event["status"] == "ok"
            picked, invalid = common.S125.decode(common.S125.json_object(event["text"]), r["shown"])
        except (ValueError, TypeError, KeyError, AttributeError, AssertionError):
            decoded = False
        ten = list(dict.fromkeys([*picked, *keys(r["order"])]))[:10]
        assert len(ten) == 10
        return {
            "iid": r["iid"], "final": ten, "invalid": invalid, "filled": 10-min(10, len(picked)),
            "decoded": decoded, "status": event["status"], "request_id": event["request_id"],
            "prompt_sha256": event["prompt_sha256"],
            "usage": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0),
        }

    try:
        result = run_tasks(common, terminal, data, settle)
    finally:
        client.close()
    print(f"terminal {arm} delivered {len(result)} x 10", flush=True)
    return result


def choice(event):
    if event["status"] == "ok":
        try:
            names = [v for k, v in json.loads(event["text"], object_pairs_hook=list) if k == "route"]
            if len(names) == 1 and names[0] in ("CORE", "ALT"):
                return names[0], "parsed"
        except (ValueError, TypeError, KeyError):
            pass
    return "CORE", "fallback"


def run_routes(out, data, gold, core, alt, common, gate):
    todo = informative(data, gold, core, alt)
    targeted = sorted(r["iid"] for r in todo if r["graph_edges"])
    targeted.sort(key=lambda i: digest((out.parent.name + ":" + i).encode()))
    g_first = set(targeted[:len(targeted)//2])
    planned = {**budget_routes(todo), "iids": [r["iid"] for r in todo]}
    folder = out / "route"
    freeze(folder / "plan.json", compact(planned).encode() + b"\n")
    common.P.MAX_OUTPUT = 128
    common.P.CAP = (planned["prompt_tokens"] + 128 * planned["requests"]) * 2
    client = common.Client(folder)
    client.gate = gate
    print(f"{out.parent.name}  route audit {compact(planned | {'iids': len(todo)})}", flush=True)

    def settle(r):
        arms = visible_arms(r)
        order = arms[::-1] if r["iid"] in g_first else arms
        responses = {}
        for arm in order:
            event = request(client, r["iid"], arm, r["prompts"][arm], r["tokens"][arm])
            selected, parse = choice(event)
            assert event["prompt_sha256"] == r["sha256"][arm]
            responses[arm] = {"route": selected, "parse": parse, "request_id": event["request_id"],
                              "status": event["status"], "source_arm": arm,
                              "usage": (event.get("prompt_tokens") or 0) + (event.get("completion_tokens") or 0)}
        if "G" not in responses:
            responses["G"] = responses["N"].copy()
        return {"iid": r["iid"], "order": order, "arms": responses}

    try:
        return run_tasks(common, folder, todo, settle)
    finally:
        client.close()


def summarize(out, data, gold, core, alt, routed, core_usage, alt_usage, terminal=None):
    detail = []
    for row in data:
        iid = row["iid"]
        target = gold[iid]
        reference, alternate = target & set(core[iid]), target & set(keys(alt[iid]))
        response = routed.get(iid)
        assert (reference != alternate) == bool(response)
        decisions = {}
        for arm in ("N", "G"):
            vote = response["arms"][arm] if response else None
            output = alt[iid] if vote and vote["route"] == "ALT" else core[iid]
            hits = target & set(keys(output))
            decisions[arm] = {
                "vote": vote, "hits": sorted(hits), "final": output if vote else None,
                "gained": sorted(hits-reference), "lost": sorted(reference-hits),
            }
        detail.append({"iid": iid, "gold": sorted(target), "fixed": sorted(reference),
                       "alternate": sorted(alternate), "arms": decisions})

    def hits(row, value):
        if value in ("fixed", "alternate"):
            return set(keys(row[value]))
        return set(keys(row["arms"][value]["hits"]))

    def compare(arm, ref):
        deltas = [(hits(r, arm), hits(r, ref)) for r in detail]
        up, down = sum(len(a)>len(b) for a,b in deltas), sum(len(a)<len(b) for a,b in deltas)
        add, lost = sum(len(a-b) for a,b in deltas), sum(len(b-a) for a,b in deltas)
        return {"gained": add, "lost": lost, "net": add-lost, "up": up, "down": down, "tied": len(detail)-up-down}

    api = rows(out / "route/requests.jsonl") if (out / "route/requests.jsonl").exists() else []
    trials = {arm: Counter(row["arms"][arm]["route"] for row in routed.values()) for arm in ("N", "G")}
    query_cost = {
        arm: sum(core_usage[r["iid"]] if r["arms"][arm]["route"] == "CORE" else alt_usage[r["iid"]]
                 for r in routed.values())
             + sum(r["arms"][arm]["usage"] for r in routed.values())
        for arm in ("N", "G")
    }
    result = {
        "cases": len(detail), "gold": sum(map(len, gold.values())), "routed_issues": len(routed),
        "hits": {k: sum(len(hits(r, k)) for r in detail) for k in ("fixed", "alternate", "N", "G")},
        "paired": {a+"_vs_"+b: compare(a,b) for a,b in (("alternate","fixed"),("N","fixed"),("G","fixed"),("G","N"))},
        "route_choices": trials,
        "changed_choices_N_to_G": sum(r["arms"]["N"]["route"]!=r["arms"]["G"]["route"] for r in routed.values()),
        "max_if_choose_best_archived": sum(max(len(r["fixed"]),len(r["alternate"])) for r in detail),
        "route_requests":len(api), "route_status":Counter(r["status"] for r in api),
        "route_tokens":sum((r.get("prompt_tokens") or 0)+(r.get("completion_tokens") or 0) for r in api),
        "history_usage_on_queried_issues": {"fixed_125_B":sum(core_usage[i] for i in routed), **query_cost},
        "issue_executions":0,
    }
    if terminal is not None:
        terminal_api = rows(out / "terminal/requests.jsonl")
        result["alternate_terminal"] = {
            "requests": len(terminal_api), "status": Counter(r["status"] for r in terminal_api),
            "with_valid_decode": sum(r["decoded"] for r in terminal.values()),
            "filled_slots": sum(r["filled"] for r in terminal.values()),
            "total_tokens":sum((r.get("prompt_tokens") or 0)+(r.get("completion_tokens") or 0) for r in terminal_api),
        }
    freeze(out / "rows.jsonl", jsonl_bytes(detail))
    freeze(out / "summary.json", (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    print(f"{out.parent.name}  {compact(result)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "run"))
    parser.add_argument("--stamp", required=True)
    args = parser.parse_args()
    outputs = [RUNS / name / (args.stamp + "-arms") for name in NAMES]
    common = shared()
    started = time.monotonic()
    if args.phase == "prepare":
        prepare(*outputs, common)
        print(f"prepare elapsed {time.monotonic()-started:.1f}s",flush=True)
        return
    a, b = [read_plan(out) for out in outputs]
    ids = [r["iid"] for r in a]
    assert ids == [r["iid"] for r in b]
    gold, core = scoring_inputs(ids)
    gate = common.Gate()
    core_usage = {i:r["prompt_tokens"]+r["completion_tokens"] for i,r in usage(REF/"20261126-arms","B").items()}
    wide_picks = {r["iid"]:r["picks"] for r in a}
    wide_usage = {r["iid"]:r["old_terminal_usage"] for r in a}
    first = run_routes(outputs[0], a, gold, core, wide_picks, common, gate)
    summarize(outputs[0], a, gold, core, wide_picks, first, core_usage, wide_usage)

    terminals = run_terminals(outputs[1], b, common, gate)
    four_picks = {i:r["final"] for i,r in terminals.items()}
    four_usage = {i:r["usage"] for i,r in terminals.items()}
    second = run_routes(outputs[1], b, gold, core, four_picks, common, gate)
    summarize(outputs[1], b, gold, core, four_picks, second, core_usage, four_usage, terminals)
    print(f"both comparisons elapsed {time.monotonic()-started:.1f}s",flush=True)


if __name__ == "__main__":
    main()
