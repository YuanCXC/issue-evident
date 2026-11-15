# -*- coding: utf-8 -*-
"""本工作区真模型忠实复现驱动：直接调冻结作者源码，不碰 beta。

顺序逐字对齐 beta exp/reproduction/native.py:135-185 的 run_agentless()，
但所有输入/输出/凭据均在本工作区：结构来自 S2、输入来自 data/ 白名单、
模型由 src/faithful/bridge.install() 接本工作区 .env、产物落 runs/。
AGENTS §7：逐题落盘、--resume、gc.collect()、每 10 题打印 RSS、memguard 闸门。
"""
from __future__ import annotations
import argparse, gc, json, os, sys, time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "009-mechanism-library" / "code"))  # memguard 闸门
from src.config.paths import PATHS
from src.config.faithful import FAITHFUL
from src.faithful import install_author_path
from src.faithful.bridge import RequestOutcomeUnknown
from src.faithful.bridge import install as install_bridge

install_author_path()
BRIDGE = install_bridge()

import agentless.fl.FL as FL
import agentless.fl.Index as IDX
import agentless.fl.combine as COMBINE
from agentless.util.preprocess_data import (
    filter_none_python, filter_out_test_files, check_contains_valid_loc,
)

def rss_mb():
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1048576.0
    except Exception:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0

class _Logger:
    def info(self, *a, **k): pass
    def debug(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass

def load_inputs():
    out = {}
    with PATHS.issues_jsonl.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            out[d["instance_id"]] = {k: d[k] for k in ("instance_id","repo","base_commit","problem_statement")}
    return out

def run_one(iid, structure, issue, outdir):
    import copy
    s = copy.deepcopy(structure)
    filter_none_python(s)
    filter_out_test_files(s)
    agent = FL.LLMFL(iid, s, issue["problem_statement"], BRIDGE["llm_model"], "openai", _Logger())
    BRIDGE["_state"]["drain"]()
    t_start = time.time()
    files, raw, traj = agent.localize()
    filtered, iraw, itraj = agent.localize_irrelevant()
    retriever = IDX.EmbeddingIndex(iid, s, issue["problem_statement"],
        persist_dir=str(outdir / "embedding-index" / iid),
        filter_type="given_files", index_type="simple",
        chunk_size=FAITHFUL.chunk_size, chunk_overlap=FAITHFUL.chunk_overlap,
        logger=_Logger(), given_files=filtered, filter_top_n=None)
    retrieved, meta, rtraj = retriever.retrieve(mock=False)
    model_file = outdir / "votes" / (iid + "-model.jsonl")
    retrieval_file = outdir / "votes" / (iid + "-retrieval.jsonl")
    combined_file = outdir / "votes" / (iid + "-combined.jsonl")
    model_file.parent.mkdir(parents=True, exist_ok=True)
    for p, ranked in ((model_file, files), (retrieval_file, retrieved)):
        p.write_text(json.dumps({"instance_id": iid, "found_files": ranked}) + chr(10), encoding="utf-8")
    if combined_file.exists():
        combined_file.unlink()
    COMBINE.combine_file_level(SimpleNamespace(
        retrieval_loc_file=str(retrieval_file), model_loc_file=str(model_file),
        output_folder=str(outdir / "votes"), output_file=str(combined_file),
        top_n=FAITHFUL.combine_top_n))
    combined = json.loads(combined_file.read_text(encoding="utf-8"))["found_files"]
    related, artifacts, trace, attempts = {}, {}, {}, 0
    for attempt in range(5):
        attempts = attempt + 1
        related, artifacts, trace = agent.localize_function_from_compressed_files(
            combined[:FAITHFUL.related_top_n], temperature=0 if attempt == 0 else 1,
            keep_old_order=False, compress_assign=True)
        if check_contains_valid_loc(related, structure=s):
            break
    api_calls = BRIDGE["_state"]["drain"]()
    return {"instance_id": iid, "found_files": combined,
            "found_related_locs": related, "function_attempts": attempts,
            "model_files": files, "irrelevant_files": filtered,
            "retrieval_files": retrieved[:20],
            "wall_s": round(time.time() - t_start, 3),
            "api_calls": api_calls,
            "gen_prompt_tokens": sum(c["prompt_tokens"] for c in api_calls),
            "gen_completion_tokens": sum(c["completion_tokens"] for c in api_calls),
            "gen_calls": len(api_calls),
            "rate_limited_calls": sum(1 for c in api_calls if c["rate_limited"])}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--structures", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    out = Path(args.outdir); out.mkdir(parents=True, exist_ok=True)
    struct_dir = Path(args.structures)
    rows_path = out / "live_rows.jsonl"
    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))
    iids = lite["instance_ids"]
    if args.limit: iids = iids[: args.limit]
    inputs = load_inputs()
    done = set()
    if args.resume and rows_path.exists():
        for line in rows_path.read_text(encoding="utf-8").splitlines():
            d = json.loads(line)
            # 协议 §1：请求失败 / 执行失败行必须重跑，不能视为已完成。
            if d.get("ok"):
                done.add(d["instance_id"])
    # 题号对齐校验
    if len(iids) != 300 or len(set(iids)) != 300:
        raise SystemExit("Lite 300 题号不齐全或不唯一，停止")
    bridge_config = {key: value for key, value in BRIDGE.items() if key != "_state"}
    (out / "bridge.json").write_text(json.dumps(bridge_config, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps({"schema": "faithful-live-v1",
        "git_rev": "346a3c6+bridge", "n_structures": 300,
        "upstream_commit": FAITHFUL.upstream_commit, "n_iids": len(iids),
        "combine_top_n": FAITHFUL.combine_top_n, "related_top_n": FAITHFUL.related_top_n,
        "chunk_size": FAITHFUL.chunk_size,
        "source": "本工作区冻结作者源码 + 本工作区 .env，不读 beta"},
        ensure_ascii=False, indent=2), encoding="utf-8")
    import memguard
    memguard.watch()
    t0 = time.time(); n = 0
    stop_reason = None
    with rows_path.open("a" if args.resume else "w", encoding="utf-8") as f:
        for idx, iid in enumerate(iids, 1):
            if iid in done: continue
            sp = struct_dir / (iid + ".json")
            if not sp.exists(): raise SystemExit("结构缺失: " + iid)
            structure = json.loads(sp.read_text(encoding="utf-8"))["structure"]
            try:
                row = run_one(iid, structure, inputs[iid], out)
                row["ok"] = True
            except RequestOutcomeUnknown as exc:
                stop_reason = "request_outcome_unknown"
                row = {"instance_id": iid, "ok": False, "class": "request_failed",
                       "error": str(exc), "api_calls": BRIDGE["_state"]["drain"]()}
            except Exception as e:
                err = str(e)[:300]
                cls = "request_failed" if ("429" in err or "重试上限" in err or "rate" in err.lower()) else "exec_failed"
                row = {"instance_id": iid, "ok": False, "class": cls, "error": err,
                       "api_calls": BRIDGE["_state"]["drain"]()}
            f.write(json.dumps(row, ensure_ascii=False) + chr(10)); f.flush()
            n += 1
            del structure; gc.collect()
            if stop_reason:
                print(f"[live] {iid} {row['error']}", flush=True)
                break
            if idx % 10 == 0 or idx == len(iids):
                print("[live] %d/%d rss=%.0fMB ok=%s elapsed=%.1fs" % (idx, len(iids), rss_mb(), row.get("ok"), time.time()-t0), flush=True)
    rows = [json.loads(l) for l in rows_path.read_text(encoding="utf-8").splitlines()]
    (out / "live_summary.json").write_text(json.dumps({"n_written": n,
        "elapsed_s": round(time.time() - t0, 1),
        "n_ok": sum(1 for r in rows if r.get("ok")),
        "stop_reason": stop_reason},
        ensure_ascii=False, indent=2), encoding="utf-8")
    if stop_reason:
        return 1
    print("LIVE_DONE n=" + str(n))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
