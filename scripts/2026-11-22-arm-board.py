"""Recompute the 098 board WITH per-task detail, and check whether newly admitted targets
were selected.

The verify mode wrote summary.json without the detail list - a defect in that script - so the
board is rebuilt here from the frozen inputs, the stored replies and 074's rows. Nothing is
re-sent.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs/s2-recovery/098-candidate-arms/20261122-arms42"
RUN074 = ROOT / "runs/s2-recovery/074-candidate-evidence/20261120-evidence42"
PRECHECK = ROOT / "runs/s2-recovery/097-candidate-replacement/20261122-precheck42/rows.jsonl"
OUT = RUN / "board.json"


def main():
    rows074 = {r["iid"]: r for r in (json.loads(l) for l in
                                     open(RUN074 / "rows.jsonl", encoding="utf-8"))}
    pre = {r["iid"]: r for r in (json.loads(l) for l in open(PRECHECK, encoding="utf-8"))}
    inputs = {}
    for p in sorted((RUN / "inputs").iterdir()):
        e = json.loads(p.read_text(encoding="utf-8"))
        inputs[e["iid"]] = e

    detail = []
    hits = {"A": {}, "B": {}, "C": {}}
    for iid, entry in inputs.items():
        target = set(entry["gold_targets"])
        for arm in ("A", "B", "C"):
            if arm == "A":
                rec = rows074[iid]["arms"]["paths"]
                picks = rec["picks"]
                value = {"error": rec.get("error"),
                         "audit": rec.get("audit") or {}}
            else:
                cp = RUN / "replies" / f"{iid}.{arm}.json"
                value = json.loads(cp.read_text(encoding="utf-8"))
                picks = value.get("picks") or []
            hit = [p for p in picks if p in target]
            hits[arm][iid] = bool(hit)
            cands = set(entry["candidates"][arm])
            detail.append({
                "iid": iid, "arm": arm, "target": sorted(target)[0],
                "hit": bool(hit), "n_picks": len(picks), "picks": picks,
                "target_in_candidates": bool(target & cands),
                "error": value.get("error"),
                "structure_error": (value.get("audit") or {}).get("structure_error"),
            })

    board = {"tasks": len(inputs),
             "arms": {a: {"hit": sum(1 for v in hits[a].values() if v)} for a in hits},
             "paired": {}}
    for x, y in (("B", "A"), ("B", "C"), ("C", "A")):
        w = sum(1 for iid in hits[x] if hits[x][iid] and not hits[y][iid])
        l = sum(1 for iid in hits[x] if not hits[x][iid] and hits[y][iid])
        board["paired"][f"{x}_vs_{y}"] = {
            "wins": w, "losses": l,
            "ties": len(hits[x]) - w - l, "net": w - l}
    # candidate-level coverage per arm
    cov = {}
    for arm in ("A", "B", "C"):
        cov[arm] = sum(1 for d in detail if d["arm"] == arm and d["target_in_candidates"])
    board["coverage"] = cov
    board["detail"] = detail
    OUT.write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"hits: A={board['arms']['A']['hit']} B={board['arms']['B']['hit']} "
          f"C={board['arms']['C']['hit']}")
    print(f"coverage: {cov}")
    for k, v in board["paired"].items():
        print(f"  {k}: {v}")

    by = {(d["iid"], d["arm"]): d for d in detail}
    print("\n=== targets B newly admitted ===")
    for iid, r in sorted(pre.items()):
        if not r["target_new_in_b"]:
            continue
        a, b, c = by[(iid, "A")], by[(iid, "B")], by[(iid, "C")]
        print(f"{iid}  target={r['target']}  replace={r['replace_count']}")
        print(f"   A in_cand={a['target_in_candidates']} hit={a['hit']}")
        print(f"   B in_cand={b['target_in_candidates']} hit={b['hit']}")
        print(f"   C in_cand={c['target_in_candidates']} hit={c['hit']}")
        print(f"   B picks={b['picks']}")

    print("\n=== targets displaced from the A tail ===")
    for iid, r in sorted(pre.items()):
        if not r["target_lost_in_b"]:
            continue
        a, b, c = by[(iid, "A")], by[(iid, "B")], by[(iid, "C")]
        print(f"{iid} target={r['target']}: A={a['hit']} B={b['hit']} C={c['hit']}")

    print("\n=== all tasks with any hit ===")
    for iid in sorted({d["iid"] for d in detail if d["hit"]}):
        a, b, c = by[(iid, "A")], by[(iid, "B")], by[(iid, "C")]
        print(f"{iid:34} A={str(a['hit']):5} B={str(b['hit']):5} C={str(c['hit']):5}")


if __name__ == "__main__":
    main()
