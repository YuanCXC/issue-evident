"""Check the zero-call source supplement on all remaining evaluation issues."""
from __future__ import annotations

import argparse
import gc
import gzip
import importlib.util
import json
import sqlite3
import time
import warnings
from contextlib import closing
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "short_menu_screen", ROOT / "scripts/2026-12-06-s3-short-menu-screen.py"
)
S192 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S192)
S191, S190, R189, S125 = S192.S191, S192.S190, S192.R189, S192.S125
EXPERIMENT = "193-s3-free-evidence-confirm"


def index_for(counts):
    return S125.P0.BM25(counts, [sum(words.values()) for words in counts])


def compact_or_full(issue, core, options, queries, meter, cap):
    first = options[:S191.NEW_CARDS]
    prompt = S191.terminal(issue, [*core, *first])
    usage = meter.prompt(prompt)
    if usage <= cap:
        return prompt, {"input_tokens": usage, "new_ranges": [row[:4] for row in first],
                        "prompt_sha256": R189.digest(prompt)}
    cues = set(S125.P0.tokenize_text(issue + "\n" + " ".join(queries)))
    return S192.compact_cards(issue, core, options, cues, meter, cap)


def prepare(out):
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    baseline = R189.read_jsonl(R189.SOURCES["base"])
    rank = R189.read_jsonl(R189.SOURCES["rank"])
    routes = R189.read_jsonl(R189.SOURCES["routes"])
    wide = R189.read_jsonl(S191.BOUND_RUN / "rows.jsonl")
    prior = R189.load("r5_anchor", "2026-11-24-s3-r5-anchor.py").load_r5()
    with S190.HISTORY.open(encoding="utf-8") as stream:
        history = {r["iid"]: r for line in stream if (r := json.loads(line))["stage"] == "B" and r["status"] == "ok"}
    dev = json.loads((S192.SOURCE / "plan.json").read_text(encoding="utf-8"))["sample"]
    ids = sorted(baseline.keys() - set(dev))
    assert history.keys() == baseline.keys() == wide.keys() and len(dev) == 48 and len(ids) == 251
    manifest = {"experiment": EXPERIMENT, "ids": ids, "excluded_development_ids": dev,
                "source_selection_freeze_sha256": sha256((S191.BOUND_RUN / "freeze.json").read_bytes()).hexdigest(),
                "model_requests": 0, "issue_executions": 0, "output_reserve": S191.FINAL_OUTPUT}
    R189.freeze_json(out / "manifest.json", manifest)
    meter = R189.S171.Meter(R189.SOURCES["tokenizer"], S191.PLAN_SYSTEM)
    destination = out / "packed.jsonl"
    completed = R189.read_jsonl(destination)
    assert completed.keys() <= set(ids)
    for iid, row in completed.items():
        assert sha256((out / "prompts" / f"{iid}.json.gz").read_bytes()).hexdigest() == row["packet_sha256"]
    pending = [iid for iid in ids if iid not in completed]
    started = time.monotonic()
    peak = 0.0
    with closing(sqlite3.connect(S125.P0.DB, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        for n, iid in enumerate(pending, 1 + len(completed)):
            local = R189.read_packet("local", iid)
            snapshot, issue = local["snapshot_id"], local["issue"]
            core = S191.original_cards(iid, baseline[iid])
            original, hist = baseline[iid]["cand"]["B"], history[iid]
            assert R189.digest(S125.build_prompt(issue, S125.present(original, iid))) == hist["prompt_sha256"]
            identities, original_keys, spans = R189.catalogue(iid, baseline[iid], rank[iid], routes[iid], local)
            cards, counts, _ = S190.read_cards(db, snapshot, identities, spans, original, "indexed")
            frozen = (S191.BOUND_RUN / "packets" / f"{iid}.json.gz").read_bytes()
            assert sha256(frozen).hexdigest() == wide[iid]["packet_sha256"]
            assert sorted(cards) == list(map(tuple, json.loads(gzip.decompress(frozen))["bound"]))
            documents = {key: count for key, count in zip(cards, counts) if key not in original_keys}
            residual = index_for(list(documents.values()))
            defaults = S191.bug_brief(issue, meter)
            r5, novel = S191.query_terms([reason for _, reason in prior.get(iid, ())], defaults, issue, residual)
            issue_menu = S191.ranked_candidates(issue, defaults, list(documents), residual)
            r5_menu = S191.ranked_candidates(issue, r5, list(documents), residual)
            blended = list(dict.fromkeys([*issue_menu[:1], *r5_menu]))[:S192.MAX_MENU]
            modes = {"issue": (issue_menu, defaults), "r5": (blended, r5)}
            total = hist["prompt_tokens"] + hist["completion_tokens"]
            cap = total - S191.FINAL_OUTPUT
            prompts, arms = {}, {}
            for name, (menu, lookup) in modes.items():
                options = S191.source_windows(db, snapshot, {name: (menu, lookup)}, cards,
                                              index_for([documents[key] for key in menu]))[name]
                prompts[name], arms[name] = compact_or_full(issue, core, options, lookup, meter, cap)
            target = out / "prompts" / f"{iid}.json.gz"
            R189.write_packet(target, {"iid": iid, "prompts": prompts})
            S125.append(destination, {"iid": iid, "snapshot_id": snapshot,
                                      "menu": list(dict.fromkeys([*issue_menu, *blended])),
                                      "menus": {name: menu for name, (menu, _) in modes.items()},
                                      "r5_novel": novel, "original": [c[:2] for c in core],
                                      "picks": [], "plan_tokens": 0, "historical_total": total,
                                      "status": "offline", "packet_sha256": sha256(target.read_bytes()).hexdigest(),
                                      "arms": arms})
            del local, frozen, cards, counts, documents, residual, options, prompts
            gc.collect()
            rss = S191.memguard.check(S191.RSS_MB, iid)
            peak = max(peak, rss)
            if n % 10 == 0 or n == len(completed) + 1 or n == len(ids):
                print(f"packed {n}/{len(ids)} rss={rss:.0f} MiB peak={peak:.0f} MiB "
                      f"cache={len(S125.P0.Pool._cache)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    assert R189.read_jsonl(destination).keys() == set(ids)
    R189.freeze_json(out / "packed-freeze.json", {"sha256": sha256(destination.read_bytes()).hexdigest()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "score"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    S191.memguard.watch(S191.RSS_MB)
    if args.stage == "prepare":
        prepare(args.out)
    else:
        S192.score(args.out, no_model=True)


if __name__ == "__main__":
    main()
