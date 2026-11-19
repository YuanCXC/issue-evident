"""Zero-call channel audit for 059: did any read-appended card ever get selected?

Distinguishes "card supply is irrelevant" from "the expansion channel is broken".
Gold is used only for scoring.
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget059_chan", ROOT / "scripts/2026-11-19-directed-budget-resume.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
b, d, m = a.b, a.d, a.m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    m.coverage.memguard.watch(2400)
    out = a.BASE / args.run_id
    rows = m.rows(out / "rows.jsonl")
    originals = {r["iid"]: r for r in m.rows(m.FROZEN)}
    chan = {arm: Counter() for arm in b.ARMS}
    tasks_with_appended_selected = {arm: [] for arm in b.ARMS}
    read_path_ever_selected = {arm: [] for arm in b.ARMS}
    read_path_ever_shown = {arm: 0 for arm in b.ARMS}
    for row in rows:
        iid = row["iid"]
        p = d.load(out / "inputs" / (iid + ".json"))
        base = {c["path"] for c in p["online"]["cards"]}
        miss = set(originals[iid]["gold_files"]) - set(p["online"]["seeds"])
        for arm in b.ARMS:
            final = d.load(out / "inputs" / (iid + "-" + arm + ".json"))
            shown = {c["path"] for c in final["cards"]}
            appended = shown - base
            ranking = row["arms"][arm]["ranking"]
            reads = set(final["reads"])
            chan[arm]["appended"] += len(appended)
            chan[arm]["appended_selected_any"] += len(appended & set(ranking))
            chan[arm]["appended_selected_top10"] += len(appended & set(ranking[:10]))
            chan[arm]["appended_selected_top5"] += len(appended & set(ranking[:5]))
            chan[arm]["appended_gold"] += len(appended & miss)
            chan[arm]["read_files_shown"] += len(reads & shown)
            chan[arm]["read_files_selected"] += len(reads & set(ranking))
            chan[arm]["read_files_selected_top5"] += len(reads & set(ranking[:5]))
            read_path_ever_shown[arm] += len(reads & shown)
            if appended & set(ranking):
                tasks_with_appended_selected[arm].append({"iid": iid, "picks": sorted(appended & set(ranking)),
                                                          "gold": sorted(appended & set(ranking) & miss)})
            if reads & set(ranking):
                read_path_ever_selected[arm].append({"iid": iid, "picks": sorted(reads & set(ranking)),
                                                     "gold": sorted(reads & set(ranking) & miss)})
    result = {"tasks": len(rows),
              "channel_counts": {arm: dict(v) for arm, v in chan.items()},
              "tasks_with_appended_card_selected": {arm: v for arm, v in tasks_with_appended_selected.items()},
              "tasks_with_read_file_selected": {arm: v for arm, v in read_path_ever_selected.items()},
              "read_files_shown_total": read_path_ever_shown,
              "api_calls": 0, "script_sha256": d.digest(Path(__file__))}
    m.save(out / "channel-audit.json", result)
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("tasks_with_appended_card_selected", "tasks_with_read_file_selected")},
                     ensure_ascii=False, indent=2))
    for arm in b.ARMS:
        print(arm, "appended-card-selected tasks", len(tasks_with_appended_selected[arm]),
              "read-file-selected tasks", len(read_path_ever_selected[arm]))


if __name__ == "__main__":
    main()