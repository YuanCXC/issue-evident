"""Run and score the frozen 37-request S3 front-route replay."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUNDLE_SHA = "0bc580c1fcb9202b43a08f54991ad0919775cab08f5780831aba85276fc0fbf3"
MODEL = "Qwen/Qwen3-8B"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stage_inputs(bundle_path, out):
    bundle = bundle_path.read_bytes()
    assert sha(bundle) == BUNDLE_SHA, "Unexpected replay bundle"
    out.mkdir(parents=True, exist_ok=True)
    frozen = out / "input.zip"
    if frozen.exists():
        assert sha(frozen.read_bytes()) == BUNDLE_SHA
    else:
        frozen.write_bytes(bundle)
    with zipfile.ZipFile(frozen) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        request_bytes = archive.read("requests.jsonl")
        scorer_source = archive.read("score_replay.py")
    assert sha(request_bytes) == manifest["requests_sha256"]
    requests = [json.loads(line) for line in request_bytes.splitlines()]
    assert len(requests) == len({r["request_id"] for r in requests}) == 37
    assert sum(r["expected_prompt_tokens"] for r in requests) == 46147
    scorer = {"__name__": "frozen_replay_scorer"}
    exec(compile(scorer_source, "score_replay.py", "exec"), scorer)
    return manifest, request_bytes, requests, scorer


def run(out, requests, scorer):
    spec = importlib.util.spec_from_file_location(
        "s3_existing_165_client", ROOT / "scripts/2026-12-03-s3-impact-scope-run.py"
    )
    existing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(existing)
    existing.S162.memguard.watch()
    expected = {
        "model": MODEL,
        "temperature": 0.3,
        "max_tokens": existing.P.MAX_OUTPUT,
        "response_format": {"type": "json_object"},
        "extra_body": {"enable_thinking": False},
    }
    assert existing.S125.MODEL == MODEL and existing.P.MAX_OUTPUT == 128
    existing.P.CAP = sum(r["expected_prompt_tokens"] + 128 for r in requests)
    assert existing.P.CAP == 50883
    for row in requests:
        body = row["request"]
        assert {k: v for k, v in body.items() if k != "messages"} == expected
        assert body["messages"][0] == {"role": "system", "content": existing.P.SYSTEM}
        assert len(body["messages"]) == 2 and body["messages"][1]["role"] == "user"
        assert sha(body["messages"][1]["content"].encode()) == row["prompt_sha256"]

    receipt_path = out / "responses.jsonl"
    receipts = (
        scorer["by_id"](scorer["jsonl"](receipt_path.read_bytes()), "request_id")
        if receipt_path.exists() else {}
    )
    assert set(receipts) <= {r["request_id"] for r in requests}
    client = existing.Client(out)
    print(f"start {out}  requests={len(requests)}  resumed={len(receipts)}", flush=True)
    try:
        for index, row in enumerate(requests, 1):
            request_id = row["request_id"]
            event = client.once(
                row["iid"], row["arm"], row["request"]["messages"][1]["content"],
                row["expected_prompt_tokens"],
            )
            assert event["request_id"] == request_id + ":1"
            assert event["prompt_sha256"] == row["prompt_sha256"]
            receipt = {
                "request_id": request_id,
                "model": MODEL,
                "prompt_sha256": event["prompt_sha256"],
                "status": event["status"],
                "text": event.get("text", ""),
                "prompt_tokens": event.get("prompt_tokens"),
                "completion_tokens": event.get("completion_tokens"),
                "finish_reason": event.get("finish_reason"),
                "latency_s": event.get("latency_s"),
            }
            if request_id in receipts:
                assert receipts[request_id] == receipt
            else:
                existing.S140.append(receipt_path, receipt)
            if index == 1 or index % 5 == 0 or index == len(requests):
                print(f"{index}/{len(requests)}  {request_id}  rss={existing.S162.memguard.rss_mb():.0f}MiB", flush=True)
    finally:
        client.close()


def score(out, manifest, request_bytes, scorer):
    responses = scorer["jsonl"]((out / "responses.jsonl").read_bytes())
    history = scorer["audited_history"](ROOT, manifest)
    result = scorer["measure"](manifest, request_bytes, responses, history)
    rows = []
    for iid in manifest["validation_ids"]:
        targets = set(map(tuple, history["gold"][iid]["target_window"]))
        outputs = {
            "CORE": history["core"][iid]["arms"]["B"]["final"],
            "EXPAND": history["expand"][iid]["arms"]["B"]["functions"],
        }
        ref = targets & set(map(tuple, outputs["CORE"]))
        routes = result["routes"].get(iid, {})
        arms = {}
        for arm in ("N", "G"):
            label = routes.get(arm)
            picks = outputs[label["route"]] if label else None
            hits = targets & set(map(tuple, picks)) if picks is not None else ref
            arms[arm] = {"route": label, "picks": picks, "hits": sorted(hits),
                         "gained": sorted(hits - ref), "lost": sorted(ref - hits)}
        rows.append({"iid": iid, "targets": sorted(targets), "fixed_hits": sorted(ref), "arms": arms})
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    result["statuses"] = {
        status: sum(r["status"] == status for r in responses)
        for status in sorted({r["status"] for r in responses})
    }
    result["prompt_tokens"] = sum(r["prompt_tokens"] or 0 for r in responses)
    result["completion_tokens"] = sum(r["completion_tokens"] or 0 for r in responses)
    result["advance_to_live_confirmation"] = result["paired"]["G_vs_fixed_125_B"]["net"] > 0
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "routes"}, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("--score-only", action="store_true")
    args = parser.parse_args()
    manifest, request_bytes, requests, scorer = stage_inputs(args.bundle, args.outdir)
    if not args.score_only:
        run(args.outdir, requests, scorer)
    score(args.outdir, manifest, request_bytes, scorer)


if __name__ == "__main__":
    main()
