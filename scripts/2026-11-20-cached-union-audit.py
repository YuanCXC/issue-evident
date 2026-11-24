"""073: reuse 071/072 outputs to audit coverage union and binding semantics."""
from collections import Counter
import gc
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import memguard

INPUTS = {
    "071": ROOT / "runs/s2-recovery/071-intersection-scale/20261120-pool290/rows.jsonl",
    "072": ROOT / "runs/s2-recovery/072-exact-identifier/20261120-pool290/rows.jsonl",
}
OUT = ROOT / "runs/s2-recovery/073-cached-union-audit/20261120-cached42"


def read(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    result = {r["iid"]: r for r in rows}
    assert len(result) == len(rows), "Duplicate task IDs"
    return result


def save(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == value, path
    else:
        path.write_text(content, encoding="utf-8")


def main():
    memguard.watch(2400)
    a, b = read(INPUTS["071"]), read(INPUTS["072"])
    assert a.keys() == b.keys() and len(a) == 42
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for iid in sorted(a):
        x, y = a[iid], b[iid]
        assert x["gold_targets"] == y["gold_targets"]
        assert set(y["target_votes"]) == set(x["gold_targets"])
        pool = set(x["members"])
        assert len(pool) == x["pool"] == y["pool"]
        inter = {p for p, m in x["members"].items() if m["symbol"] and m["test"]}
        assert len(inter) == x["intersection_size"]
        # 072 saved only a prefix of edges, not complete per-file membership.
        known = {e["file"] for e in y["evidence"]}
        assert known <= pool and len(known) <= y["pool_files_with_reference"]
        n = y["pool_files_with_reference"]
        lower = max(len(inter | known), n)
        upper = min(len(pool), len(inter) + n - len(inter & known))
        assert lower <= upper
        targets = []
        for t in x["gold_targets"]:
            targets.append({"path": t, "in_071": t in inter,
                            "in_072": y["target_votes"][t] > 0,
                            "votes_072": y["target_votes"][t],
                            "rank_072": y["arms"]["exact_ident"]["gold_ranks"][t]})
        rows.append({"iid": iid, "pool": len(pool), "size_071": len(inter),
                     "size_072": n, "known_072_member_count": len(known),
                     "size_union": lower if lower == upper else None,
                     "size_union_lower": lower, "size_union_upper": upper,
                     "targets": targets})
        gc.collect()
        memguard.check(2400, iid)
    histogram = Counter((t["in_071"], t["in_072"]) for r in rows for t in r["targets"])
    one_vote = [{"iid": r["iid"], **t} for r in rows for t in r["targets"] if t["votes_072"] == 1]

    spec = importlib.util.spec_from_file_location("audit072", ROOT / "scripts/2026-11-20-exact-identifier.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sample = "from alpha import wanted\nfrom beta import unrelated\ndef test_case():\n    wanted()\n"
    refs, imports = module.test_references("tests/test_sample.py", sample)
    files = module.bound_files("tests/test_sample.py", imports, {
        "alpha": {"alpha.py"}, "alpha.wanted": {"alpha.py"},
        "beta": {"beta.py"}, "beta.unrelated": {"beta.py"}})
    assert set(refs) == {"wanted"} and files == {"alpha.py", "beta.py"}
    summary = {
        "tasks": len(rows), "targets": sum(histogram.values()),
        "coverage_071": histogram[True, True] + histogram[True, False],
        "coverage_072": histogram[True, True] + histogram[False, True],
        "coverage_both": histogram[True, True],
        "coverage_union": sum(v for k, v in histogram.items() if any(k)),
        "coverage_neither": histogram[False, False],
        "only_072": [{"iid": r["iid"], "path": t["path"]} for r in rows for t in r["targets"]
                     if t["in_072"] and not t["in_071"]],
        "only_071": [{"iid": r["iid"], "path": t["path"]} for r in rows for t in r["targets"]
                     if t["in_071"] and not t["in_072"]],
        "median_size_071": statistics.median(r["size_071"] for r in rows),
        "median_size_072": statistics.median(r["size_072"] for r in rows),
        "median_union_size_lower": statistics.median(r["size_union_lower"] for r in rows),
        "median_union_size_upper": statistics.median(r["size_union_upper"] for r in rows),
        "union_size_status": "Only bounds: 072 evidence is a truncated prefix; membership was not fully saved.",
        "one_vote_targets": one_vote,
        "one_vote_targets_at_most20": sum(t["rank_072"] <= 20 for t in one_vote),
        "binding_reproducer": {"source": sample, "references": sorted(refs),
                               "files_receiving_votes": sorted(files),
                               "unreferenced_import_receives_vote": "beta.py" in files},
        "actual_model_calls": 0,
        "inputs_canonical_json_sha256": {
            k: sha256(json.dumps(read(p), ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8")).hexdigest()
            for k, p in INPUTS.items()},
    }
    row_path = OUT / "rows.jsonl"
    if row_path.exists():
        assert read(row_path) == {r["iid"]: r for r in rows}
    else:
        with row_path.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
    save(OUT / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in {"one_vote_targets", "only_071", "inputs_canonical_json_sha256"}},
                     ensure_ascii=False, indent=2))
    print(f"RSS={memguard.rss_mb():.1f}MiB; Pool instances=0")


if __name__ == "__main__":
    main()
