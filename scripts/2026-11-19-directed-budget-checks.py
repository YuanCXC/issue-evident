"""Offline property, exact binding and no-resend checks for 058; no API client."""
from __future__ import annotations

import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import random

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("budget058_checks", ROOT/"scripts/2026-11-19-directed-budget.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261119-budget36")
    args = parser.parse_args()
    assert Path(args.run_id).name == args.run_id and args.run_id not in (".", "..")
    out = b.BASE/args.run_id
    b.m.coverage.memguard.watch(2400)
    b.fixture_tests()
    rng = random.Random(5801)
    for _ in range(250):
        candidates = [{"id": i+1, "path": str(i), "origins": sorted(rng.sample(range(1, 6), rng.randint(1, 4))),
                       "cost": rng.randint(1, 14)} for i in range(8)]
        scores = {x["id"]: rng.randint(1, 4) for x in candidates}
        for c in candidates:
            assert abs(b.objective([c], scores)-scores[c["id"]]) < 1e-10
        for arm in b.ARMS:
            paths = b.allocate(candidates, scores, arm)
            chosen = [c for c in candidates if c["path"] in paths]
            assert len(paths) == len(set(paths)) <= 3 and sum(c["cost"] for c in chosen) <= 42
        # Randomized diminishing returns and monotonicity independently of the greedy trace.
        for k in range(7):
            small, large, new = candidates[:k], candidates[:k+1], candidates[-1]
            first = b.objective(small+[new], scores)-b.objective(small, scores)
            second = b.objective(large+[new], scores)-b.objective(large, scores)
            assert first+1e-10 >= second >= -1e-10
    # The gate's shared plans and partially completed arms must not be sent twice.
    fixture = out/"offline-fixtures"
    prompt = "No network checkpoint fixture"
    digest = sha256(prompt.encode()).hexdigest()
    b.r.persist(fixture/"inputs/checkpoint.json", {"prompt_sha256": digest})
    expected = {"scores": {"1": 4}, "reply": {"event": {"prompt_sha256": digest}}, "error": None}
    b.r.persist(fixture/"plans/checkpoint.json", expected)
    class NoRequests:
        def request(self, *args, **kwargs):
            raise AssertionError("A completed shared plan was resent")
    assert b.request_plan(NoRequests(), fixture, "checkpoint", []) == expected
    result = {"status": "PASS", "random_seed": 5801, "randomized_cases": 250,
              "checks": ["normalized singleton score", "submodularity", "monotonicity", "read and line budgets",
                         "strict numeric decoding", "shared plan checkpoint does not resend"], "api_requests": 0,
              "runner_sha256": b.d.digest(ROOT/"scripts/2026-11-19-directed-budget.py"),
              "checks_script_sha256": b.d.digest(Path(__file__))}
    if (out/"manifest.json").exists():
        manifest = b.validate_frozen(out)
        count = 0
        for iid in manifest["iids"]:
            p = b.d.load(out/"inputs"/(iid+".json"))
            assert set(p["online"]) == {"issue", "seeds", "seed_evidence", "cards"}
            assert not set(p["online"]["seeds"]) & {c["path"] for c in p["candidates"]}
            assert [c["id"] for c in p["candidates"]] == list(range(1, len(p["candidates"])+1))
            for c in p["candidates"]:
                assert c["origins"] == sorted({x["seed"] for x in c["relations"]})
                assert len(c["origins"]) == len(c["relations"]) and 1 <= c["cost"] <= 14
            rendered = json.loads(p["prompt"].split("\n", 1)[1])
            assert set(rendered) == {"issue", "already_read", "new_targets"}
            assert p["prompt"] == b.plan_prompt(p["online"], p["candidates"])
            assert p["prompt_sha256"] == sha256(p["prompt"].encode()).hexdigest()
            count += 1
        result["frozen_tasks_checked"] = count
    b.m.save(out/"offline-checks.json", result)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
