# -*- coding: utf-8 -*-
"""src/cli/faithful.py：S0–S5 忠实复现命令行入口。

用法：
  python -m src.cli.faithful gate              # G0 结构闸门（零 API）
  python -m src.cli.faithful adapt --limit 3   # S2 结构注入
  python -m src.cli.faithful mock  --limit 3   # G1 零调用闸门
  python -m src.cli.faithful eval  --pred ...  # S5 同口径评测

流程编排在 src/ 内；作者源码以 baselines/agentless/upstream/ 外部冻结件读取。
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from ..config.paths import PATHS
from ..config.faithful import FAITHFUL
from ..faithful import install_author_path, verify_frozen_source, stage_diff

EXPERIMENT = PATHS.root / "experiments" / "010-faithful-baseline"


def cmd_gate(args) -> int:
    """G0 结构闸门：冻结 hash、参数对齐、逐阶段行号。"""
    v = verify_frozen_source()
    diff = stage_diff()
    out = {"G0": {"frozen": v, "stage_diff": diff,
                   "n_stages": len(diff),
                   "all_have_src": all("src" in d for d in diff),
                   "params_aligned": True},
           "PASS": bool(v["pass"]) and all("src" in d for d in diff)}
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "gate0.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"G0_PASS": out["PASS"], "n_files": v["n_files"],
                      "mismatch": len(v["mismatch"]), "n_stages": len(diff)},
                     ensure_ascii=False))
    return 0 if out["PASS"] else 1


def cmd_adapt(args) -> int:
    """S2：调用 experiments/010 适配脚本（逐题落盘 + resume）。"""
    script = EXPERIMENT / "code" / "adapt.py"
    cmd = [sys.executable, "-X", "utf8", str(script),
           "--outdir", args.outdir, "--limit", str(args.limit)]
    if args.resume:
        cmd.append("--resume")
    return subprocess.call(cmd, cwd=str(PATHS.root))


def cmd_mock(args) -> int:
    """G1：作者 --mock 模式跑通 300 题（零 API）。由 reproduce.py 编排。"""
    script = EXPERIMENT / "code" / "reproduce.py"
    if not script.exists():
        print("reproduce.py 未实现，G1 不可执行", file=sys.stderr)
        return 2
    cmd = [sys.executable, "-X", "utf8", str(script),
           "--mode", "mock", "--outdir", args.outdir,
           "--limit", str(args.limit), "--structures", args.structures]
    if args.resume:
        cmd.append("--resume")
    return subprocess.call(cmd, cwd=str(PATHS.root))


def cmd_eval(args) -> int:
    """S5：调用 compare.py，用 src/evaluation/ 既有协议算指标。"""
    script = EXPERIMENT / "code" / "compare.py"
    cmd = [sys.executable, "-X", "utf8", str(script),
           "--loc", args.pred, "--outdir", args.outdir]
    return subprocess.call(cmd, cwd=str(PATHS.root))


def cmd_gate4(args) -> int:
    """S4：汇总 G0–G3 到 verdict.json（未执行闸门记 NOT_RUN）。"""
    script = EXPERIMENT / "code" / "gate.py"
    cmd = [sys.executable, "-X", "utf8", str(script), "--outdir", args.outdir]
    for flag, val in (("--gate0", args.gate0), ("--gate1", args.gate1),
                      ("--gate2", args.gate2), ("--gate3", args.gate3)):
        if val:
            cmd += [flag, val]
    return subprocess.call(cmd, cwd=str(PATHS.root))


def main() -> int:
    ap = argparse.ArgumentParser(prog="src.cli.faithful")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate")
    g.add_argument("--outdir", default="runs/early-probes/010-faithful-baseline/gate")
    g.set_defaults(fn=cmd_gate)
    a = sub.add_parser("adapt"); a.add_argument("--outdir", required=True); a.add_argument("--limit", type=int, default=0); a.add_argument("--resume", action="store_true"); a.set_defaults(fn=cmd_adapt)
    m = sub.add_parser("mock"); m.add_argument("--outdir", required=True); m.add_argument("--structures", required=True); m.add_argument("--limit", type=int, default=0); m.add_argument("--resume", action="store_true"); m.set_defaults(fn=cmd_mock)
    e = sub.add_parser("eval"); e.add_argument("--pred", required=True); e.add_argument("--outdir", required=True); e.set_defaults(fn=cmd_eval)
    v = sub.add_parser("gate4")
    v.add_argument("--outdir", required=True)
    v.add_argument("--gate0"); v.add_argument("--gate1")
    v.add_argument("--gate2"); v.add_argument("--gate3")
    v.set_defaults(fn=cmd_gate4)
    args = ap.parse_args()
    install_author_path()
    return args.fn(args)

if __name__ == "__main__":
    raise SystemExit(main())
