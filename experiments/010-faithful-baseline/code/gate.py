# -*- coding: utf-8 -*-
"""S4 闸门汇总：把 G0–G3 的独立判据合成 verdict.json。

诚实约束：未执行的闸门一律记 NOT_RUN，不得因 G0/G1 通过就写 PASS。
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def read_json(p):
    p = Path(p)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--gate0", default=None)
    ap.add_argument("--gate1", default=None)
    ap.add_argument("--gate2", default=None)
    ap.add_argument("--gate3", default=None)
    args = ap.parse_args()

    g0 = read_json(args.gate0) if args.gate0 else None
    g1 = read_json(args.gate1) if args.gate1 else None
    g2 = read_json(args.gate2) if args.gate2 else None
    g3 = read_json(args.gate3) if args.gate3 else None
    if isinstance(g3, dict) and "G3" in g3:
        g3 = g3["G3"]

    def status(obj, key=None):
        if obj is None:
            return "NOT_RUN"
        if key and isinstance(obj, dict) and key in obj:
            return "PASS" if obj[key] else "FAIL"
        if isinstance(obj, dict) and "PASS" in obj:
            return "PASS" if obj["PASS"] else "FAIL"
        if isinstance(obj, dict):
            reported = obj.get("status")
            if reported in ("PASS", "FAIL", "NOT_RUN"):
                return reported
            if reported == "NOT_EVALUATED":
                return "NOT_RUN"
        return "UNKNOWN"

    gates = {
        "G0_structure": status(g0, "PASS"),
        "G1_zero_call": status(g1, "PASS"),
        "G2_ablation_direction": status(g2),
        "G3_same_caliber_magnitude": status(g3),
    }
    all_pass = all(v == "PASS" for v in gates.values())
    s6_allowed = all_pass  # S6 机制挂载硬闸
    verdict = {
        "gates": gates,
        "evidence": {
            "G0": args.gate0, "G1": args.gate1,
            "G2": args.gate2, "G3": args.gate3,
        },
        "all_pass": all_pass,
        "S6_allowed": s6_allowed,
        "note": "G2/G3 需真模型批次；未执行即 NOT_RUN，不写 PASS。",
    }
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "verdict.json").write_text(
        json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(verdict, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
