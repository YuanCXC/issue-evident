"""Replay 144 output and compare budget-matched deterministic block selection on 140."""
from __future__ import annotations

import argparse
import gc
import importlib.util
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "s144_runner", ROOT / "scripts/2026-11-30-s3-frozen-nav-joint-fill.py")
S144 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S144)

import memguard  # noqa: E402

S143, S142, S140 = S144.S143, S144.S142, S144.S140
EXPERIMENT = "145-s3-mechanical-blocks"
RUNS = S142.RUNS / EXPERIMENT
SOURCE_144 = S142.RUNS / "144-s3-frozen-nav-joint-fill/20261130T101931-arms"
MATCHED = ("anchor_blocks", "anchor_files", "window_rank")


def hit_set(targets, values):
    return sorted(set(targets).intersection(values))


def audit_144(tasks):
    import json

    tasks = {t["iid"]: t for t in tasks}
    reference = {r["iid"]: r for r in S142.rows(S143.REFERENCE)}
    precheck = json.loads((SOURCE_144 / "precheck.json").read_text(encoding="utf-8"))
    inputs = {r["iid"]: r for r in precheck["rows"]}
    requests = {e["request_id"]: e for e in S142.rows(SOURCE_144 / "requests.jsonl")
                if e["stage"] == "B" and e["status"] == "ok"}
    detail = []
    for row in S142.rows(SOURCE_144 / "rows.jsonl"):
        iid = row["iid"]
        task, meta, ref = tasks[iid], inputs[iid], reference[iid]
        result = row["arms"]["B"]
        event = requests[result["request_id"]]
        assert S144.score_reply(task, meta, event, "B") == result
        reply, _ = S143.parse_reply(event["text"])
        raw = reply.get("functions", [])
        raw = raw if isinstance(raw, list) else []
        direct = set(result["direct"])
        eligible = set(meta["eligible"]) - direct
        missing_readable = (set(meta["readable"]) - direct).intersection(row["targets"])
        appended = {}
        for position, value in enumerate(raw[S144.KEEP:], S144.KEEP + 1):
            vid = S144.parse_id(value, task)
            if type(vid) is int and vid in eligible:
                appended.setdefault(vid, position)
        replay_tail = list(appended)[:S144.FILL]
        old_direct = set(ref["kept"]).intersection(row["targets"])
        old_recovered = set(ref["filled_hit"])
        final = set(result["hits"])
        detail.append({"iid": iid, "raw_count": len(raw), "legal_extra_count": len(eligible),
                       "missing_readable": sorted(missing_readable),
                       "raw_mentions": [{"function": vid, "position": appended[vid]}
                                        for vid in sorted(missing_readable.intersection(appended))],
                       "formal_tail_hits": result["tail_hits"],
                       "replay_tail": replay_tail,
                       "replay_hits": hit_set(row["targets"], direct.union(replay_tail)),
                       "retained_old_direct": sorted(final.intersection(old_direct)),
                       "retained_old_recovered": sorted(final.intersection(old_recovered)),
                       "old_recovered_now_direct": sorted(direct.intersection(old_recovered)),
                       "lost_old_direct": sorted(old_direct - final),
                       "lost_old_recovered": sorted(old_recovered - final),
                       "new_hits": sorted(final - old_direct - old_recovered)})
    assert len(detail) == len(tasks) == 48
    fields = ("missing_readable", "raw_mentions", "formal_tail_hits", "replay_hits", "retained_old_direct",
              "retained_old_recovered", "old_recovered_now_direct", "lost_old_direct", "lost_old_recovered",
              "new_hits")
    return {"tasks": len(detail), **{field: sum(len(r[field]) for r in detail) for field in fields},
            "only_seven": sum(r["raw_count"] == S144.KEEP for r in detail),
            "only_seven_with_three_legal": sum(r["raw_count"] == S144.KEEP and
                                               r["legal_extra_count"] >= S144.FILL for r in detail),
            "mention_positions": sorted(entry["position"] for r in detail for entry in r["raw_mentions"]),
            "rows": detail}


class BlockSources:
    def __init__(self, task, kept, source):
        self.source = source
        self.cap = task["per_func_tok"]
        self.members = {b["block"]: [m for m in b["members"] if m["id"] not in kept]
                        for b in task["blocks"]}
        self.paths = {b["block"]: b["path"] for b in task["blocks"]}
        self.cached = {}

    def render(self, bid):
        if bid not in self.cached:
            count = 0
            visible = []
            source = self.source[self.paths[bid]]
            for member in self.members[bid]:
                _, info = S140.S137.render_exec(source, member["start"], member["end"], self.cap)
                count += info["tok"]
                if info["code_lines"] > 0:
                    visible.append(member["id"])
            self.cached[bid] = count, visible
        return self.cached[bid]

    def resources(self, selected):
        return {"blocks": len(selected), "candidates": sum(len(self.members[b]) for b in selected),
                "source_tokens": sum(self.render(b)[0] for b in selected)}

    def take(self, order, caps):
        selected = []
        slots, tokens = caps["candidates"], caps["source_tokens"]
        for bid in order:
            if len(selected) == caps["blocks"] or slots == 0:
                break
            size = len(self.members[bid])
            if not 0 < size <= slots:
                continue
            cost, _ = self.render(bid)
            if cost <= tokens:
                selected.append(bid)
                slots -= size
                tokens -= cost
        return selected

    def evaluate(self, selected, missing, recovered):
        pool = {m["id"] for bid in selected for m in self.members[bid]}
        visible = {vid for bid in selected for vid in self.render(bid)[1]}
        return {"selected": selected, **self.resources(selected), "readable_candidates": len(visible),
                "nominal_targets": hit_set(missing, pool), "readable_targets": hit_set(missing, visible),
                "historical_recovered_readable": hit_set(recovered, visible)}


def replay_task(task, ref):
    kept = set(ref["kept"])
    targets = {t["win_rank"] for t in task["targets_window"]}
    missing = targets - kept
    recovered = set(ref["filled_hit"])
    anchors = list(dict.fromkeys(task["id_to_block"][str(vid)] for vid in ref["kept"]))
    anchor_paths = {task["keys"][vid - 1][0] for vid in kept}
    world = sources = None
    try:
        world = S140.P1.P1World(task["iid"], query_mode="single")
        sources = BlockSources(task, kept, world.content)
        ranks = ((min(m["id"] for m in members), bid)
                 for bid, members in sources.members.items() if members)
        ranked = [bid for _, bid in sorted(ranks)]
        file_ranked = [bid for bid in ranked if sources.paths[bid] in anchor_paths]
        caps = sources.resources(ref["nav_blocks"])
        alternatives = {"independent_raw": ref["nav_blocks"], "historical_140": ref["picked_138"],
                        "anchor_blocks": sources.take(anchors[:S143.BLOCK_LIMIT], caps),
                        "anchor_files": sources.take(file_ranked, caps), "window_rank": sources.take(ranked, caps)}
        arms = {arm: sources.evaluate(bids, missing, recovered) for arm, bids in alternatives.items()}
        for arm in MATCHED:
            assert all(arms[arm][k] <= value for k, value in caps.items())
        assert arms["historical_140"]["nominal_targets"] == sorted(ref["pool_targets"])
        anchor_pool = S143.nominal_pool(task, anchors[:S143.BLOCK_LIMIT], kept)
        wide_pool = {vid for vid, key in enumerate(task["keys"], 1) if key[0] in anchor_paths} - kept
        return {"iid": task["iid"], "kept": ref["kept"], "missing": sorted(missing),
                "historical_recovered": sorted(recovered), "budget": caps, "arms": arms,
                "raw_anchor_diagnostic": {"candidates": len(anchor_pool),
                                          "historical_recovered": hit_set(recovered, anchor_pool)},
                "all_files_diagnostic": {"candidates": len(wide_pool),
                                         "historical_recovered": hit_set(recovered, wide_pool)}}
    finally:
        if world is not None:
            world.close()
        del world, sources
        gc.collect()


def summarise(records, elapsed, peak):
    all_arms = ("independent_raw", "historical_140", *MATCHED)
    arms = {}
    for arm in all_arms:
        observed = [r["arms"][arm] for r in records]
        arms[arm] = {"nominal_targets": sum(len(r["nominal_targets"]) for r in observed),
                     "readable_targets": sum(len(r["readable_targets"]) for r in observed),
                     "readable_three_slot_upper": sum(min(S144.FILL, len(r["readable_targets"]))
                                                      for r in observed),
                     "historical_recovered_readable": sum(len(r["historical_recovered_readable"])
                                                          for r in observed),
                     "candidate_median": statistics.median(r["candidates"] for r in observed),
                     "blocks_median": statistics.median(r["blocks"] for r in observed),
                     "source_tokens": sum(r["source_tokens"] for r in observed),
                     "readable_vs_independent": S144.compare((r["arms"]["independent_raw"]["readable_targets"],
                                                              r["arms"][arm]["readable_targets"])
                                                             for r in records)}
    diagnostics = {}
    for field in ("raw_anchor_diagnostic", "all_files_diagnostic"):
        diagnostics[field] = {"candidate_median": statistics.median(r[field]["candidates"] for r in records),
                              "covered_historical_recovered": sum(len(r[field]["historical_recovered"])
                                                                 for r in records)}
    return {"experiment": EXPERIMENT, "tasks": len(records), "model_calls": 0,
            "missed_by_140_top7": sum(len(r["missing"]) for r in records),
            "historical_recovered": sum(len(r["historical_recovered"]) for r in records),
            "arms": arms, "diagnostics": diagnostics, "elapsed_s_this_invocation": round(elapsed, 1),
            "sampled_peak_rss_mib": round(peak, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, required=True)
    args = parser.parse_args()
    memguard.watch(S140.S.RSS_LIMIT)
    tasks = S140.load_precheck(S142.PRECHECK)
    cohort, _ = S140.S.load_sample()
    assert [t["iid"] for t in tasks] == cohort
    assert len(tasks) == 48 and sum(len(t["targets_window"]) for t in tasks) == 68
    historical = {r["iid"]: r for r in S142.rows(S143.REFERENCE)}
    assert set(historical) == set(cohort)
    out = args.outdir
    out.mkdir(parents=True, exist_ok=True)
    audited = audit_144(tasks)
    S143.write_json(out / "replay_144.json", audited)
    print(S142.dump({k: v for k, v in audited.items() if k != "rows"}), flush=True)
    row_file = out / "rows.jsonl"
    records = S142.rows(row_file)
    done = {r["iid"] for r in records}
    assert len(done) == len(records) and done <= set(cohort)
    start = time.monotonic()
    peak = memguard.rss_mb()
    for task in tasks:
        iid = task["iid"]
        if iid in done:
            continue
        row = replay_task(task, historical[iid])
        S140.append(row_file, row)
        records.append(row)
        rss = memguard.check(S140.S.RSS_LIMIT, iid)
        peak = max(peak, rss)
        if len(records) % 4 == 0 or len(records) == 1:
            print(f"{len(records)}/{len(tasks)} {iid} rss={rss:.0f}MiB "
                  f"pool_cache={len(S140.P0.Pool._cache)} elapsed={time.monotonic()-start:.0f}s", flush=True)
    summary = summarise(records, time.monotonic() - start, peak)
    S143.write_json(out / "summary.json", summary)
    print(S142.dump(summary), flush=True)


if __name__ == "__main__":
    main()
