"""Compare unrestricted and reserved function slots after frozen 140 block navigation."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import time
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s143_runner", ROOT / "scripts/2026-11-30-s3-joint-selection.py")
S143 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S143)

import memguard  # noqa: E402

S140 = S143.S140
S142 = S143.S142
EXPERIMENT = "144-s3-frozen-nav-joint-fill"
RUNS = S142.RUNS / EXPERIMENT
KEEP, FILL, N_OUT = S143.KEEP, S143.FILL, S143.N_OUT
ARMS = ("A", "B")
TEXT_A = S140.S.TEXT_A
TEXT_B = TEXT_A.split("Read the issue and the functions, then choose")[0] + (
    "Read the issue and the functions. Choose the seven functions most likely to require edits, most "
    "likely first, from any functions in the window. Then append up to three additional functions from "
    "the selected block function IDs listed in the input. All IDs must be distinct. Choose only by id. Return "
    'one JSON object {"functions":[{"id":1},{"id":2}]}.\n'
)


def digest(text):
    return sha256(text.encode()).hexdigest()


def shared_input(task, blocks):
    payload = json.loads(task["prompts"]["A"][len(TEXT_A):])
    entries = payload["functions"]
    selected = set(blocks)
    assert len(selected) == len(blocks) <= S143.BLOCK_LIMIT
    members = [(b["path"], mm) for b in task["blocks"] if b["block"] in selected
               for mm in b["members"]]
    eligible = sorted(mm["id"] for _, mm in members)
    assert len(eligible) == len(set(eligible))
    visible = set()
    if members:
        world = None
        try:
            world = S140.P1.P1World(task["iid"], query_mode="single")
            for path, member in members:
                vid = member["id"]
                head = entries[vid - 1].split("\n", 1)[0]
                body, info = S140.S137.render_exec(world.content[path], member["start"],
                                                  member["end"], task["per_func_tok"])
                assert info["tok"] <= task["per_func_tok"]
                entries[vid - 1] = "\n".join([head, *body])
                if info["code_lines"]:
                    visible.add(vid)
        finally:
            if world is not None:
                world.close()
            del world
            gc.collect()
    assert len(entries) == task["n_func"]
    assert all(entry.startswith(f"[{i}]") for i, entry in enumerate(entries, 1))
    payload["selected_block_function_ids"] = eligible
    return S142.dump(payload), eligible, visible


def prepare(tasks, reference, nav_requests):
    prepared = []
    for index, task in enumerate(tasks, 1):
        iid = task["iid"]
        ref = reference[iid]
        nav = nav_requests[iid]
        assert nav["prompt_sha256"] == digest(task["prompts"]["nav"])
        body, eligible, visible = shared_input(task, ref["nav_blocks"])
        prompts = {"A": TEXT_A + body, "B": TEXT_B + body}
        estimates = {arm: S140.m.estimate(prompt) for arm, prompt in prompts.items()}
        if max(estimates.values()) > S140.S.INPUT_CAP:
            raise RuntimeError(f"Second-stage input exceeds the estimated input limit: {iid}")
        targets = {t["win_rank"] for t in task["targets_window"]}
        missing = targets - set(ref["kept"])
        meta = {"iid": iid, "targets": sorted(targets), "n_func": task["n_func"],
                "nav_blocks": ref["nav_blocks"], "nav_request_id": nav["request_id"],
                "eligible": eligible, "readable": sorted(visible),
                "readable_missing_140": sorted(visible.intersection(missing)),
                "readable_recovered_140": sorted(visible.intersection(ref["filled_hit"])),
                "shared_input_sha256": digest(body), "estimates": estimates,
                "prompt_sha256": {arm: digest(prompt) for arm, prompt in prompts.items()}}
        prepared.append((task, prompts, meta))
        rss = memguard.check(S140.S.RSS_LIMIT, iid)
        if index % 12 == 0 or index == len(tasks):
            print(f"precheck {index}/{len(tasks)} rss={rss:.0f}MiB "
                  f"pool_cache={len(S140.P0.Pool._cache)}", flush=True)
    return prepared


def parse_id(value, task):
    if isinstance(value, dict):
        value = next((value[key] for key in ("id", "function", "idx") if key in value), None)
    return S142.normalize_reference(value, task["id_to_block"])


def score_reply(task, meta, event, arm):
    response, partial_field = S143.parse_reply(event["text"])
    raw = response.get("functions")
    raw = raw if isinstance(raw, list) else []
    direct, tail, seen = [], [], set()
    eligible = set(meta["eligible"])
    checks = {"returned": len(raw), "over": max(0, len(raw) - N_OUT),
              "invalid_direct": 0, "invalid_tail": 0, "duplicate": 0, "outside_blocks": 0}
    for position, value in enumerate(raw[:N_OUT]):
        vid = parse_id(value, task)
        first = position < KEEP
        if type(vid) is not int or not 1 <= vid <= task["n_func"]:
            checks["invalid_direct" if first else "invalid_tail"] += 1
            continue
        if vid in seen:
            checks["duplicate"] += 1
            continue
        if not first and arm == "B" and vid not in eligible:
            checks["outside_blocks"] += 1
            continue
        seen.add(vid)
        (direct if first else tail).append(vid)
    targets = set(meta["targets"])
    return {"direct": direct, "tail": tail, "final": direct + tail,
            "direct_hits": sorted(targets.intersection(direct)),
            "tail_hits": sorted(targets.intersection(tail)),
            "hits": sorted(targets.intersection(direct + tail)), "checks": checks,
            "request_id": event["request_id"], "prompt_sha256": event["prompt_sha256"],
            "finish_reason": event.get("finish_reason"), "partial_field": partial_field}


def request_arm(client, iid, arm, prompt):
    for attempt in range(3):
        previous_count = len(client.events)
        try:
            client.request(iid, arm, prompt)
        except RuntimeError:
            new = client.events[previous_count:]
            last = new[-1] if new else {}
            if (attempt == 2 or last.get("status") != "service_failure"
                    or last.get("http") not in (500, 502, 503, 504)):
                raise
            delay = 15 * (attempt + 1)
            print(f"  {arm} retry HTTP {last['http']} after {delay}s", flush=True)
            time.sleep(delay)
        else:
            return next(e for e in reversed(client.events) if e["iid"] == iid
                        and e["stage"] == arm and e["status"] == "ok")


def compare(pairs):
    diffs, gained, lost = [], 0, 0
    for baseline, tested in pairs:
        diffs.append(len(tested) - len(baseline))
        gained += len(set(tested) - set(baseline))
        lost += len(set(baseline) - set(tested))
    up, down = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    return {"up": up, "down": down, "same": diffs.count(0), "gained": gained,
            "lost": lost, "net": gained - lost, "sign_p": S140._sign_test(up, down)}


def summarise(records, requests, history, elapsed, peak):
    ok = [e for e in requests if e["status"] == "ok"]
    ids = {r["iid"] for r in records}
    prior = [e for e in history if e["iid"] in ids]
    nav = [e for e in prior if e["stage"] == "nav"]
    nav_prompt_tokens = sum(e["prompt_tokens"] or 0 for e in nav)
    nav_completion_tokens = sum(e["completion_tokens"] or 0 for e in nav)
    targets = sum(len(r["targets"]) for r in records)
    arms = {}
    for arm in ARMS:
        observed = [r["arms"][arm] for r in records]
        events = [r for r in ok if r["stage"] == arm and r["iid"] in ids]
        hits = sum(len(r["hits"]) for r in observed)
        second_input = sum(e["prompt_tokens"] or 0 for e in events)
        second_output = sum(e["completion_tokens"] or 0 for e in events)
        arms[arm] = {"direct_hits": sum(len(r["direct_hits"]) for r in observed),
                     "tail_hits": sum(len(r["tail_hits"]) for r in observed),
                     "final_hits": hits, "recall10": hits / targets if targets else None,
                     "full10": sum(len(r["final"]) == N_OUT for r in observed),
                     "short_direct": sum(len(r["direct"]) < KEEP for r in observed),
                     "outside_blocks": sum(r["checks"]["outside_blocks"] for r in observed),
                     "over_returned": sum(r["checks"]["over"] for r in observed),
                     "invalid": sum(r["checks"]["invalid_direct"] + r["checks"]["invalid_tail"]
                                    for r in observed),
                     "duplicates": sum(r["checks"]["duplicate"] for r in observed),
                     "finish_length": sum(r["finish_reason"] == "length" for r in observed),
                     "second_input_tokens": second_input, "second_output_tokens": second_output,
                     "two_call_input_tokens": nav_prompt_tokens + second_input,
                     "two_call_total_tokens": nav_prompt_tokens + nav_completion_tokens + second_input + second_output,
                     "vs_140": compare((r["baseline_hits"], r["arms"][arm]["hits"]) for r in records)}
    return {"experiment": EXPERIMENT, "model": S140.MODEL, "tasks": len(records),
            "targets_window": targets, "arms": arms,
            "B_vs_A_final": compare((r["arms"]["A"]["hits"], r["arms"]["B"]["hits"]) for r in records),
            "B_vs_A_direct": compare((r["arms"]["A"]["direct_hits"], r["arms"]["B"]["direct_hits"])
                                     for r in records),
            "history_140": {"direct_hits": sum(len(r["baseline_direct_hits"]) for r in records),
                            "final_hits": sum(len(r["baseline_hits"]) for r in records),
                            "three_call_input_tokens": sum(e["prompt_tokens"] or 0 for e in prior),
                            "three_call_total_tokens": sum((e["prompt_tokens"] or 0) +
                                                           (e["completion_tokens"] or 0) for e in prior),
                            "nav_input_tokens": nav_prompt_tokens, "nav_output_tokens": nav_completion_tokens},
            "requests": {"attempts": len(requests), "ok": len(ok), "nav_new": 0,
                         "by_stage": {arm: sum(e["stage"] == arm for e in ok) for arm in ARMS},
                         "new_input_tokens": sum(e["prompt_tokens"] or 0 for e in ok),
                         "new_output_tokens": sum(e["completion_tokens"] or 0 for e in ok)},
            "elapsed_s_this_invocation": round(elapsed, 1), "sampled_peak_rss_mib": round(peak, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--check-inputs", action="store_true")
    args = parser.parse_args()

    memguard.watch(S140.S.RSS_LIMIT)
    tasks = S140.load_precheck(S142.PRECHECK)
    cohort, _ = S140.S.load_sample()
    assert [t["iid"] for t in tasks] == cohort
    assert len(tasks) == 48 and sum(len(t["targets_window"]) for t in tasks) == 68
    reference = {r["iid"]: r for r in S142.rows(S143.REFERENCE)}
    history = [e for e in S142.rows(S143.REFERENCE.with_name("requests.jsonl")) if e["status"] == "ok"]
    nav = {e["iid"]: e for e in history if e["stage"] == "nav"}
    assert set(reference) == set(nav) == set(cohort)
    prepared = prepare(tasks, reference, nav)
    inputs = [meta for _, _, meta in prepared]
    nav_estimate = sum(e["estimate"] for e in nav.values())
    precheck = {"tasks": len(inputs), "readable_missing_140": sum(len(r["readable_missing_140"]) for r in inputs),
                "readable_recovered_140": sum(len(r["readable_recovered_140"]) for r in inputs),
                "estimated_140_three_call": sum(e["estimate"] for e in history),
                "estimated_two_call": {arm: nav_estimate + sum(r["estimates"][arm] for r in inputs) for arm in ARMS},
                "max_second_input_estimate": {arm: max(r["estimates"][arm] for r in inputs) for arm in ARMS}}
    print(S142.dump(precheck), flush=True)
    if args.check_inputs:
        return

    out = args.outdir or RUNS / f"{S140.ts()}-arms"
    out.mkdir(parents=True, exist_ok=True)
    S143.write_json(out / "precheck.json", {**precheck, "rows": inputs})
    row_file = out / "rows.jsonl"
    records = S142.rows(row_file)
    done = {r["iid"] for r in records}
    assert len(done) == len(records) and done <= set(cohort)
    begin = time.monotonic()
    peak = memguard.rss_mb()
    client = S140.Client(out)
    print(f"out={out} done={len(done)}/{len(tasks)} model={S140.MODEL}", flush=True)
    try:
        for index, (task, prompts, meta) in enumerate(prepared):
            iid = task["iid"]
            if iid in done:
                continue
            scores = {}
            order = ARMS if index % 2 == 0 else ARMS[::-1]
            print(f"{len(records)+1}/{len(tasks)} {iid} order={','.join(order)}", flush=True)
            for arm in order:
                event = request_arm(client, iid, arm, prompts[arm])
                assert event["prompt_sha256"] == meta["prompt_sha256"][arm]
                scores[arm] = score_reply(task, meta, event, arm)
            baseline = reference[iid]
            row = {"iid": iid, "targets": meta["targets"], "nav_blocks": meta["nav_blocks"],
                   "shared_input_sha256": meta["shared_input_sha256"], "call_order": order,
                   "baseline_direct_hits": sorted(set(baseline["kept"]).intersection(meta["targets"])),
                   "baseline_hits": baseline["b_hit"], "arms": scores}
            S140.append(row_file, row)
            records.append(row)
            rss = memguard.check(S140.S.RSS_LIMIT, iid)
            peak = max(peak, rss)
            direct = [len(scores[arm]["direct_hits"]) for arm in ARMS]
            final = [len(scores[arm]["hits"]) for arm in ARMS]
            print(f"  done={len(records)}/{len(tasks)} direct={direct} final={final} "
                  f"rss={rss:.0f}MiB pool_cache={len(S140.P0.Pool._cache)} "
                  f"elapsed={time.monotonic()-begin:.0f}s", flush=True)
    finally:
        client.close()
        summary = summarise(records, S142.rows(out / "requests.jsonl"), history,
                            time.monotonic() - begin, peak)
        S143.write_json(out / "summary.json", summary)
        print(S142.dump(summary), flush=True)


if __name__ == "__main__":
    main()
