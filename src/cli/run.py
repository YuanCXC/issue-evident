"""批量定位：逐题落盘、断点续跑、内存闸门。

## 三条硬约束（AGENTS.md 第 7 节）

1. 逐题新建世界视图，**每轮必须释放**（Locator 用 with 管理快照缓存）
2. 脚本**自带**内存闸门，不依赖人工盯
3. 逐题落盘，中断后可断点续跑，不许只能从头再跑

## 产物

  <outdir>/manifest.json   配置、代码版本、数据摘要
  <outdir>/rows.jsonl      逐题结果（可断点续跑）
  <outdir>/summary.json    汇总与配对检验

## 用法

  python -m src.cli.run --limit 20
  python -m src.cli.run --arm P1 --outdir runs/locator/p1
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..config.paths import PATHS
from ..config.registry import REGISTRY_OBJ
from ..config.settings import SETTINGS, Settings
from ..data.cache import check_memory, rss_mb, watch_memory
from ..data.issues import lite_ids
from ..pipeline.arms import ARM_NAMES, apply_arm
from ..pipeline.locator import Locator


def _git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=str(PATHS.root), capture_output=True, text=True,
                             timeout=10)
        return (out.stdout or "").strip()
    except Exception:
        return ""


def _manifest(settings: Settings, args) -> Dict:
    warns = REGISTRY_OBJ.validate_settings(settings)
    return {
        "created_at": datetime.now().isoformat(),
        "git_rev": _git_rev(),
        "settings": settings.to_dict(),
        "registry_warnings": warns,
        "args": {k: v for k, v in vars(args).items()},
        "data": {
            "db": str(PATHS.db_file),
            "issues": str(PATHS.issues_jsonl),
            "snapshot_map": str(PATHS.derived_snapshot_map),
        },
    }


def run_batch(iids: List[str], settings: Settings, outdir: Path,
              client=None, resume: bool = True, mem_limit_mb: float = 6000,
              log_every: int = 25) -> Dict:
    """跑一批题。返回汇总。"""
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"

    done = set()
    if resume and rows_path.exists():
        with rows_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["iid"])
                except Exception:
                    pass

    todo = [i for i in iids if i not in done]
    print("题数 %d（已完成 %d，待跑 %d）" % (len(iids), len(done), len(todo)))
    t0 = time.time()
    n_ok = 0

    fh = rows_path.open("a", encoding="utf-8")
    try:
        with Locator(settings=settings, client=client) as loc:
            for n, iid in enumerate(todo, 1):
                try:
                    res = loc.locate(iid, trace_on=False)
                    rec = {"iid": iid,
                           "pred": [list(p) for p in res.pred],
                           "report": {k: v for k, v in res.report.items()
                                      if k not in ("pred",)},
                           "ledger": res.ledger.summary() if res.ledger else {},
                           "wall_s": round(res.wall_s, 3)}
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fh.flush()
                    n_ok += 1
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    print("  [error] %s: %s" % (iid, exc))
                    fh.write(json.dumps({"iid": iid, "error": str(exc)},
                                        ensure_ascii=False) + "\n")
                    fh.flush()
                if n % log_every == 0:
                    cur = check_memory(mem_limit_mb, note="run_batch")
                    print("  %3d/%d  RSS=%.0fMB  %.0fs"
                          % (n, len(todo), cur, time.time() - t0), flush=True)
    finally:
        fh.close()

    print("完成 %d 题，耗时 %.0fs，RSS %.0fMB"
          % (n_ok, time.time() - t0, rss_mb()))
    return {"n_done": n_ok, "outdir": str(outdir),
            "wall_s": round(time.time() - t0, 1)}


def main(argv: Optional[List[str]] = None):
    ap = argparse.ArgumentParser(prog="src.cli.run",
                                 description="批量定位（零调用或多调用）")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--arm", default=None,
                    help="使用已冻结的臂：%s" % ", ".join(ARM_NAMES))
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--mem-limit-mb", type=float, default=6000)
    ap.add_argument("--no-client", action="store_true",
                    help="零调用模式：不调模型，只输出候选序")
    args = ap.parse_args(argv)

    watch_memory(args.mem_limit_mb)

    settings = apply_arm(args.arm) if args.arm else SETTINGS
    iids = sorted(lite_ids())
    if args.limit:
        iids = iids[:args.limit]

    outdir = Path(args.outdir) if args.outdir else (
        PATHS.runs / "locator" /
        (datetime.now().strftime("%Y%m%dT%H%M") +
         "-" + (args.arm or "default")))
    memory = PATHS.missing()
    if memory:
        print("!! 缺失必需文件：%s" % ", ".join(memory))
        return 2

    manifest = _manifest(settings, args)
    if manifest["registry_warnings"]:
        print("!! 非默认方法（必须写进报告）：")
        for w in manifest["registry_warnings"]:
            print("   " + w)

    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print("输出 %s" % outdir)

    client = None
    if not args.no_client:
        from ..reasoning.client import LLMClient
        client = LLMClient()
        if not client.configured():
            print("!! 模型凭据未配置；改用零调用模式")
            client = None

    return 0 if run_batch(iids, settings, outdir, client=client,
                          resume=not args.no_resume,
                          mem_limit_mb=args.mem_limit_mb) else 1


if __name__ == "__main__":
    sys.exit(main())
