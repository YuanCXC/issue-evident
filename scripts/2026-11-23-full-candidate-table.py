"""111 paid: give the existing Qwen the full S1 11-300 path list and let it pick five files.

Why this round exists: the 074 and 100 path arms recovered 18 and 19 of the 42 missed files, but
both were shown only the frozen S1 ranks 11-60 as a 50-slot candidate table. The stage's agreed
range is ranks 11-300 (290 slots), and that full table has never been offered to the model. This
round offers exactly that and nothing else.

Frozen design, fixed before any request:

  Candidate table   The frozen S1 ranks 11-300, in S1 order, paths only. The first 50 entries are
                    asserted identical to 099/074's frozen table, so the head of the list is the
                    same object earlier batches saw.
  Prompt            The 074/100 instruction verbatim, with the single substitution of the slot
                    count word (50 -> 290) so the prompt does not state a false number. Everything
                    else, including "position is a weak prior, not evidence", is unchanged.
  Model             Qwen/Qwen3-8B on api.siliconflow.cn, temperature 0.3, max_tokens 1536,
                    json_object, enable_thinking false. Same configuration as 074/054/100.
  Budget            One request per task, 42 tasks. Five files maximum per reply. Zero source
                    reads beyond the path strings in the prompt.
  Scoring           hit@5 = at least one gold file among the returned paths.
  Comparators       dir_import = 10 (primary), control = 11 (best zero-call), sr_next5 = 7,
                    func_proj = 8. Path arm 19 is quoted as context only.
  Decision rule     Improvement counts only if it significantly exceeds dir_import = 10 on the
                    same 42 tasks. Otherwise this stage closes as "no mechanism meets the goal".

Cost is accounted from the provider's own usage fields, not from an estimate.

Modes:
  prepare   zero-call: build inputs, print exact token estimate, write nothing to the API
  gate      two tasks, both must return a legal five-pick
  run       all 42 tasks, one request each
  verify    recompute the scoreboard from stored replies
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

spec = importlib.util.spec_from_file_location(
    "search111", ROOT / "scripts/2026-11-19-cross-file-search.py")
search = importlib.util.module_from_spec(spec)
spec.loader.exec_module(search)

coverage_spec = importlib.util.spec_from_file_location(
    "cov111", ROOT / "scripts/2026-11-19-s1-file-window-coverage.py")
coverage = importlib.util.module_from_spec(coverage_spec)
coverage_spec.loader.exec_module(coverage)

EXPERIMENT = "111-full-candidate-table"
BASE = ROOT / "runs" / EXPERIMENT
FEATURES = ROOT / "runs/s2-recovery/110-judgment-rule/20261123-judgment/features.jsonl"
RUN099 = ROOT / "runs/s2-recovery/099-id-output/20261122-id42"
PRIOR = ROOT / "runs/s2-recovery/109-mechanical-baselines/20261123-base299/rows.jsonl"

PICKS = 5
SLOTS = 290  # the full pool when the repository has that many files; 6 tasks are smaller
ARMS = ("full",)

# 074/100 instruction, verbatim, with only the slot count corrected to that task's real table
# size. Six tasks have a pool smaller than 290 (69, 77, 84, 178, 179, 181), so the number is
# per task; everything else in the instruction is unchanged.
INSTRUCTION_TEMPLATE = (
    "You are looking at a fixed list of @SLOTS@ candidate files from a Python repository. "
    "These candidates are what a retrieval stage proposed next; the issue is unresolved.\n"
    "Choose the FIVE candidates most likely to contain the implementation the issue needs. "
    "Use the exact path strings from the candidate list.\n"
    "Candidates are given in ranking order; position is a weak prior, not evidence.\n"
    "Reply with one JSON object only: "
    "{\"pick\": [{\"path\": \"...\", \"why\": \"...\"}, ...]}\n"
)


def instruction(slots):
    return INSTRUCTION_TEMPLATE.replace("@SLOTS@", str(slots))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def persist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_prompt(issue, paths):
    payload = {"issue": issue, "candidates": paths}
    return instruction(len(paths)) + json.dumps(payload, ensure_ascii=False)


def decode(parsed, allowed):
    """First five returned items; valid unique paths in order. No auto-fill, as in 074/100."""
    audit = {"structure_error": False, "out_of_table": [], "duplicate": [],
             "short_answer": False, "n_items": 0}
    if not isinstance(parsed, dict):
        audit["structure_error"] = True
        return [], audit
    raw = parsed.get("pick")
    if not isinstance(raw, list):
        audit["structure_error"] = True
        return [], audit
    audit["n_items"] = len(raw)
    picks, seen = [], set()
    for item in raw[:PICKS]:
        value = item.get("path") if isinstance(item, dict) else item
        if not isinstance(value, str) or not value.strip():
            continue
        path = value.strip()
        if path not in allowed:
            audit["out_of_table"].append(path)
            continue
        if path in seen:
            audit["duplicate"].append(path)
            continue
        seen.add(path)
        picks.append(path)
    if len(picks) < PICKS:
        audit["short_answer"] = True
    return picks, audit


def task_inputs():
    """Candidate table from 110's frozen pool; issue text and gold from 099."""
    features = {json.loads(l)["iid"]: json.loads(l)
                for l in open(FEATURES, encoding="utf-8") if l.strip()}
    issues = {}
    for p in sorted((RUN099 / "inputs").iterdir()):
        entry = json.loads(p.read_text(encoding="utf-8"))
        issues[entry["iid"]] = entry
    tasks = {}
    for iid, feature in features.items():
        entry = issues[iid]
        table = [{"id": i + 1, "path": c["path"], "s1_rank": c["s1_rank"]}
                 for i, c in enumerate(feature["candidates"])]
        assert len(table) >= PICKS, f"{iid}: {len(table)} slots"
        assert [r["s1_rank"] for r in table] == list(range(11, 11 + len(table))), \
            f"{iid}: rank order"
        assert table[0]["path"] == entry["table"][0]["path"], f"{iid}: head differs from 099"
        assert [r["path"] for r in table[:50]] == [r["path"] for r in entry["table"]], \
            f"{iid}: first 50 differ from the frozen 099 table"
        tasks[iid] = {"iid": iid, "issue": entry["issue"], "table": table,
                      "gold_targets": entry["gold_targets"]}
    return tasks


def prepare(out):
    tasks = task_inputs()
    (out / "inputs").mkdir(parents=True, exist_ok=True)
    rows, hashes = [], {}
    for iid in sorted(tasks):
        task = tasks[iid]
        slots = len(task["table"])
        prompt = build_prompt(task["issue"], [r["path"] for r in task["table"]])
        assert prompt.index(instruction(slots)) == 0, "instruction must be the prefix"
        assert f"fixed list of {slots} candidate files" in prompt
        entry = {"iid": iid, "issue": task["issue"], "table": task["table"],
                 "gold_targets": task["gold_targets"], "prompt": prompt, "slots": slots,
                 "prompt_chars": len(prompt),
                 "estimate": search.estimate(prompt)}
        path = out / "inputs" / f"{iid}.json"
        persist(path, entry)
        hashes[iid] = digest(path)
        rows.append(entry)
    persist(out / "manifest.json", {
        "experiment": EXPERIMENT, "task_count": len(rows), "picks": PICKS,
        "slots_by_task": {r["iid"]: r["slots"] for r in rows},
        "instruction_template": INSTRUCTION_TEMPLATE,
        "instruction_template_sha256": hashlib.sha256(
            INSTRUCTION_TEMPLATE.encode()).hexdigest(),
        "input_hashes": hashes,
        "model": search.MODEL, "system": search.SYSTEM})
    est = sorted(r["estimate"] for r in rows)
    total = sum(est)
    print(json.dumps({
        "tasks": len(rows),
        "slots_by_task_summary": {s: sum(1 for r in rows if r["slots"] == s)
                                  for s in sorted({r["slots"] for r in rows})},
        "estimate_per_task_min": est[0], "estimate_per_task_median": est[len(est) // 2],
        "estimate_per_task_max": est[-1], "estimate_total": total,
        "prompt_chars_median": sorted(r["prompt_chars"] for r in rows)[len(rows) // 2],
    }, ensure_ascii=False, indent=2))
    print("\n=== prepare only, no API call made ===")


def scoreboard(out):
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in open(PRIOR, encoding="utf-8") if l.strip()}
    entries = {json.loads(p.read_text(encoding="utf-8"))["iid"]:
               json.loads(p.read_text(encoding="utf-8"))
               for p in sorted((out / "inputs").iterdir())}
    detail, hits = [], {}
    for iid in sorted(entries):
        entry = entries[iid]
        reply_path = out / "replies" / f"{iid}.full.json"
        value = json.loads(reply_path.read_text(encoding="utf-8")) if reply_path.exists() else {}
        picks = value.get("picks") or []
        target = set(entry["gold_targets"])
        hit = bool(set(picks) & target)
        hits[iid] = hit
        detail.append({
            "iid": iid, "picks": picks, "n_picks": len(picks), "hit": hit,
            "complete": len(picks) == PICKS,
            "target_in_table": bool(target & {r["path"] for r in entry["table"]}),
            "audit": value.get("audit"), "error": value.get("error"),
        })
    calls = []
    requests_path = out / "requests.jsonl"
    if requests_path.exists():
        for line in requests_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                calls.append(json.loads(line))

    def paired(arm):
        iids = sorted(entries)
        only_full = sum(1 for i in iids if hits[i] and not prior[i]["arms"][arm]["hit"])
        only_arm = sum(1 for i in iids if prior[i]["arms"][arm]["hit"] and not hits[i])
        both = sum(1 for i in iids if hits[i] and prior[i]["arms"][arm]["hit"])
        return {"only_full": only_full, "only_baseline": only_arm, "both": both,
                "neither": len(iids) - only_full - only_arm - both,
                "p": exact_p(only_full, only_full + only_arm)}

    board = {
        "tasks": len(entries),
        "slots": SLOTS,
        "full_hit5": sum(1 for v in hits.values() if v),
        "complete": sum(1 for d in detail if d["complete"]),
        "baselines": {arm: sum(1 for r in prior.values() if r["arms"][arm]["hit"])
                      for arm in ("sr_next5", "func_proj", "dir_import")},
        "control_zero_call": 11,
        "path_arm_reference": 19,
        "paired": {arm: paired(arm) for arm in ("dir_import", "func_proj", "sr_next5")},
        "actual": {
            "requests": len(calls),
            "ok": sum(1 for c in calls if c.get("status") == "ok"),
            "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
            "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
            "latency_s": round(sum(c.get("latency_s") or 0 for c in calls), 1),
        },
        "detail": detail,
    }
    persist(out / "board.json", board)
    print(json.dumps({k: v for k, v in board.items() if k != "detail"},
                     ensure_ascii=False, indent=2))
    return board


def exact_p(k, n):
    from math import comb
    if n == 0:
        return 1.0
    lo = min(k, n - k)
    return min(1.0, 2 * sum(comb(n, i) for i in range(lo + 1)) / (2 ** n))


def run(out, limit, gate):
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(INSTRUCTION_TEMPLATE.encode()).hexdigest() == \
        manifest["instruction_template_sha256"], "instruction changed after freeze"
    for iid, h in manifest["input_hashes"].items():
        assert digest(out / "inputs" / f"{iid}.json") == h, f"input changed: {iid}"
    entries = {json.loads(p.read_text(encoding="utf-8"))["iid"]:
               json.loads(p.read_text(encoding="utf-8"))
               for p in sorted((out / "inputs").iterdir())}
    todo = sorted(entries)
    if gate:
        todo = todo[:2]
    if limit:
        todo = todo[:limit]

    client = search.Client(out)
    try:
        for n, iid in enumerate(todo, 1):
            checkpoint = out / "replies" / f"{iid}.full.json"
            if checkpoint.exists():
                print(f"  {n}/{len(todo)} {iid} cached", flush=True)
                continue
            parsed = client.request(iid, "full", entries[iid]["prompt"])
            picks, audit = decode(parsed, {r["path"] for r in entries[iid]["table"]})
            persist(checkpoint, {"picks": picks, "audit": audit, "parsed": parsed})
            print(f"  {n}/{len(todo)} {iid} picks={len(picks)} "
                  f"oob={len(audit['out_of_table'])}", flush=True)
    finally:
        client.client.close()
    persist(out / "completion.json", {"requests": len(todo)})
    if gate:
        ok = 0
        for iid in todo:
            p = out / "replies" / f"{iid}.full.json"
            if p.exists():
                value = json.loads(p.read_text(encoding="utf-8"))
                ok += int(len(value["picks"]) == PICKS)
        status = "PASS" if ok == len(todo) else "FAIL"
        persist(out / "gate.json", {"status": status, "tasks": len(todo), "legal_five": ok})
        print(f"gate {status}: {ok}/{len(todo)} legal five-picks")
        return 0 if status == "PASS" else 1
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("selftest", "prepare", "gate", "run", "verify"))
    ap.add_argument("--run-id", default="20261123-full290")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    assert Path(a.run_id).name == a.run_id and a.run_id not in (".", "..")
    out = BASE / a.run_id
    if a.mode == "selftest":
        allowed = {f"pkg/m{i}.py" for i in range(3)}
        picks, audit = decode({"pick": [{"path": "pkg/m0.py"}, {"path": "pkg/m0.py"},
                                        {"path": "nope.py"}, {"path": "pkg/m1.py"}]}, allowed)
        assert picks == ["pkg/m0.py", "pkg/m1.py"], picks
        assert audit["duplicate"] == ["pkg/m0.py"] and audit["out_of_table"] == ["nope.py"]
        assert audit["short_answer"] is True
        assert decode({"pick": "x"}, allowed)[1]["structure_error"] is True
        assert decode([], allowed)[1]["structure_error"] is True
        assert f"fixed list of {SLOTS} candidate files" in instruction(SLOTS)
        print("selftest PASS")
        return 0
    if a.mode == "prepare":
        prepare(out)
        return 0
    if a.mode == "verify":
        scoreboard(out)
        return 0
    return run(out, a.limit, a.mode == "gate")


if __name__ == "__main__":
    sys.exit(main())
