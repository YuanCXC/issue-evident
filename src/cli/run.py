"""批量定位：逐题落盘、断点续跑、内存闸门。

## 三条硬约束（AGENTS.md 第 7 节）

1. 逐题新建世界视图，**每轮必须释放**（Locator 用 with 管理快照缓存）
2. 脚本**自带**内存闸门，不依赖人工盯
3. 逐题落盘，中断后可断点续跑，不许只能从头再跑

## 产物（int2 schema：全中间数据）

  <outdir>/manifest.json    schema 版本、代码版本、settings_hash、父批次
  <outdir>/rows.jsonl       逐题汇总（pred / report / ledger / wall_s），续跑热路径
  <outdir>/details.jsonl    逐题全中间数据（约束 / 判断 / 函数体 / 动作日志 / 候选键）
  <outdir>/calls.jsonl      逐题模型原始 prompt + 输出 + usage（可精确回放）
  <outdir>/summary.json     全量汇总（跑完写出）

三个 jsonl 按 iid 逐行对齐、逐题追加；断点续跑时以 rows 的 iid 集合为准。
目录名后缀 -int1 / -int2 区分落盘 schema 版本；不同 settings_hash 的产物不混算。

## 用法

  python -m src.cli.run --limit 20
  python -m src.cli.run --arm P1 --outdir runs/locator/<ts>-p1-int2
"""
from __future__ import annotations

import argparse
import hashlib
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

SCHEMA_VERSION = "int2"
LAYERS_SAVED = ("candidate_keys", "constraints", "plan_raw", "judgments",
                "judge_raw", "engine_log", "func_states", "body_raw",
                "trace_events", "calls")


def _git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=str(PATHS.root), capture_output=True, text=True,
                             timeout=10)
        return (out.stdout or "").strip()
    except Exception:
        return ""


def _settings_hash(settings: Settings) -> str:
    """冻结配置的指纹。不同 hash 的产物绝不混算。"""
    raw = json.dumps(settings.to_dict(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _manifest(settings: Settings, args) -> Dict:
    warns = REGISTRY_OBJ.validate_settings(settings)
    sdict = settings.to_dict()
    return {
        "created_at": datetime.now().isoformat(),
        "schema_version": SCHEMA_VERSION,
        "layers_saved": list(LAYERS_SAVED),
        "git_rev": _git_rev(),
        "settings_hash": _settings_hash(settings),
        "settings": sdict,
        "registry_warnings": warns,
        "args": {k: v for k, v in vars(args).items()},
        "parent_run": getattr(args, "parent_run", None),
        "align_note": "rows / details / calls 三文件按 iid 逐行对齐，逐题追加；"
                      "续跑以 rows 的 iid 集合为准",
        "resume_note": "中断后重跑同一 --outdir 即续跑；三文件同时以 a 模式打开",
        "data": {
            "db": str(PATHS.db_file),
            "issues": str(PATHS.issues_jsonl),
            "snapshot_map": str(PATHS.derived_snapshot_map),
        },
    }


def _drain_calls(client) -> list:
    """取走本 client 累积的调用记录（含完整 prompt / 原始输出）。"""
    if client is None or not hasattr(client, "drain_calls"):
        return []
    return client.drain_calls()


def _write_summary(outdir: Path, res: Dict) -> None:
    (outdir / "summary.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


def run_batch(iids: List[str], settings: Settings, outdir: Path,
               client=None, resume: bool = True, mem_limit_mb: float = 6000,
               log_every: int = 25, write_summary: bool = True) -> Dict:
    """跑一批题。三文件逐题对齐落盘，返回汇总。"""
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    details_path = outdir / "details.jsonl"
    calls_path = outdir / "calls.jsonl"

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

    fr = rows_path.open("a", encoding="utf-8")
    fd = details_path.open("a", encoding="utf-8")
    fc = calls_path.open("a", encoding="utf-8")
    try:
        with Locator(settings=settings, client=client) as loc:
            for n, iid in enumerate(todo, 1):
                try:
                    res = loc.locate(iid, trace_on=True)
                    rep = res.report or {}
                    _im = rep.pop("_interim", None) or {}
                    calls = _drain_calls(client)
                    rec = {"iid": iid,
                           "pred": [list(p) for p in res.pred],
                           "report": {k: v for k, v in rep.items()
                                      if k not in ("pred",)},
                           "ledger": res.ledger.summary() if res.ledger else {},
                           "wall_s": round(res.wall_s, 3)}
                    detail = {"iid": iid, "schema_version": SCHEMA_VERSION,
                              "interim": _im,
                              "trace_events": list(res.trace.events)
                              if res.trace is not None else []}
                    call_rec = {"iid": iid, "schema_version": SCHEMA_VERSION,
                                "n_calls": len(calls), "calls": calls}
                    fr.write(json.dumps(rec, ensure_ascii=False) + chr(10))
                    fd.write(json.dumps(detail, ensure_ascii=False) + chr(10))
                    fc.write(json.dumps(call_rec, ensure_ascii=False) + chr(10))
                    fr.flush(); fd.flush(); fc.flush()
                    n_ok += 1
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    print("  [error] %s: %s" % (iid, exc))
                    err = {"iid": iid, "error": str(exc)}
                    fr.write(json.dumps(err, ensure_ascii=False) + chr(10))
                    fd.write(json.dumps(err, ensure_ascii=False) + chr(10))
                    fc.write(json.dumps(err, ensure_ascii=False) + chr(10))
                    fr.flush(); fd.flush(); fc.flush()
                if n % log_every == 0:
                    cur = check_memory(mem_limit_mb, note="run_batch")
                    print("  %3d/%d  RSS=%.0fMB  %.0fs"
                          % (n, len(todo), cur, time.time() - t0), flush=True)
    finally:
        fr.close(); fd.close(); fc.close()

    summary = {"schema_version": SCHEMA_VERSION,
               "n_done": n_ok, "n_tasks": len(iids),
               "outdir": str(outdir),
               "wall_s": round(time.time() - t0, 1),
               "rows": str(rows_path), "details": str(details_path),
               "calls": str(calls_path)}
    if write_summary:
        _write_summary(outdir, summary)
    print("完成 %d 题，耗时 %.0fs，RSS %.0fMB"
          % (n_ok, time.time() - t0, rss_mb()))
    return summary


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
    ap.add_argument("--parent-run", default=None,
                    help="本批次由哪个旧批次升级而来（写进 manifest，便于追溯）")
    ap.add_argument("--schema", default=SCHEMA_VERSION,
                    help="落盘 schema 版本，写进目录名与 manifest")
    args = ap.parse_args(argv)

    watch_memory(args.mem_limit_mb)

    settings = apply_arm(args.arm) if args.arm else SETTINGS
    iids = sorted(lite_ids())
    if args.limit:
        iids = iids[:args.limit]

    outdir = Path(args.outdir) if args.outdir else (
        PATHS.runs / "locator" /
        (datetime.now().strftime("%Y%m%dT%H%M") +
         "-" + (args.arm or "default") + "-" + args.schema))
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
