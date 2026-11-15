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
from src.faithful.attempts import index_attempts, request_failure_limit_reached
from src.faithful.bridge import RateLimitExhausted, RequestOutcomeUnknown
from src.faithful.bridge import install as install_bridge

install_author_path()
BRIDGE = install_bridge()

import agentless.fl.FL as FL
import agentless.fl.Index as IDX
import agentless.fl.combine as COMBINE
from agentless.util.model import request_chatgpt_engine
from agentless.util.preprocess_data import (
    filter_none_python, filter_out_test_files, check_contains_valid_loc,
)


def check_index_metadata(metadata):
    """当前 Document 对空正文不渲染元数据，保留作者的半个分块检查。"""
    doc = IDX.Document(text="", metadata=metadata, metadata_template="### {key}: {value}")
    rendered = doc.get_metadata_str(mode=IDX.MetadataMode.EMBED)
    prompt = f"Metadata:\n{rendered}\n-----\nCode:"
    return IDX.num_tokens_from_messages(prompt, "text-embedding-3-small") <= IDX.Settings.chunk_size // 2


IDX.check_meta_data = check_index_metadata
# 作者重新打开磁盘索引时走 Settings 的默认模型，沿用同一实际 embedding 角色。
IDX.Settings.embed_model = IDX.OpenAIEmbedding(model_name=BRIDGE["embedding_model"])


def checkpoint_file_stage(outdir, iid, stage, localize, reused_stages):
    directory = outdir / "file-stages" / iid
    path = directory / f"{stage}.json"
    if path.is_file():
        reused_stages.append(stage)
        return json.loads(path.read_text(encoding="utf-8"))

    files, _, _ = localize()
    directory.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(files, ensure_ascii=False), encoding="utf-8")
    temp_path.replace(path)
    return files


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
    reused_stages = []
    files = checkpoint_file_stage(outdir, iid, "localize", agent.localize, reused_stages)
    filtered = checkpoint_file_stage(outdir, iid, "irrelevant", agent.localize_irrelevant, reused_stages)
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
            "reused_file_stages": reused_stages,
            "wall_s": round(time.time() - t_start, 3),
            "api_calls": api_calls,
            "gen_prompt_tokens": sum(c["prompt_tokens"] for c in api_calls),
            "gen_completion_tokens": sum(c["completion_tokens"] for c in api_calls),
            "gen_calls": len(api_calls),
            "rate_limited_calls": sum(1 for c in api_calls if c["rate_limited"])}


def run_preflight(out):
    """只发一次探测请求，将开销与逐题账本分开。"""
    drain = BRIDGE["_state"]["drain"]
    drain()
    config = {
        "model": BRIDGE["llm_model"],
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_tokens": 16,
        "temperature": 0,
    }
    probe = {"unix_time": time.time(), "model": config["model"], "status": "ok"}
    try:
        request_chatgpt_engine(config, _Logger(), max_retries=1)
    except RateLimitExhausted:
        probe["status"] = "quota_blocked"
    except RequestOutcomeUnknown:
        probe["status"] = "request_outcome_unknown"
    except Exception as exc:
        probe["status"] = "request_failed"
        probe["exception"] = type(exc).__name__
        probe["http_status"] = getattr(exc, "status_code", None)
    probe["api_calls"] = drain()
    with (out / "preflight.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(probe, ensure_ascii=False) + "\n")
    print(f"[preflight] {probe['model']} {probe['status']}", flush=True)
    return probe["status"] == "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--structures", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--preflight-only", action="store_true", help="验证本地输入并探测模型一次")
    args = ap.parse_args()
    out = Path(args.outdir)
    struct_dir = Path(args.structures).resolve()
    rows_path = out / "live_rows.jsonl"
    manifest_path = out / "manifest.json"
    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))
    cohort = lite["instance_ids"]
    if len(cohort) != FAITHFUL.file_denominator or len(set(cohort)) != len(cohort):
        raise SystemExit("Lite 300 题号不齐全或不唯一，停止")
    if not 0 <= args.limit <= len(cohort):
        ap.error(f"--limit 必须在 0 到 {len(cohort)} 之间")
    iids = cohort[:args.limit] if args.limit else cohort
    inputs = load_inputs()
    missing = [iid for iid in iids if iid not in inputs or not (struct_dir / f"{iid}.json").is_file()]
    if missing:
        raise SystemExit(f"缺少任务输入或结构，共 {len(missing)} 道，首题 {missing[0]}")
    bridge_config = {key: value for key, value in BRIDGE.items() if key != "_state"}
    manifest = {"schema": "faithful-live-v2", "n_structures": len(iids),
        "upstream_commit": FAITHFUL.upstream_commit, "n_iids": len(iids),
        "structures": str(struct_dir), "bridge": bridge_config,
        "combine_top_n": FAITHFUL.combine_top_n, "related_top_n": FAITHFUL.related_top_n,
        "chunk_size": FAITHFUL.chunk_size,
        "source": "本工作区冻结作者源码 + 本工作区 .env，不读 beta"}
    by_iid = {}
    if rows_path.exists():
        if not args.resume and not args.preflight_only:
            raise SystemExit("输出目录已有逐题记录，请使用 --resume 或新目录")
        if args.resume:
            if not manifest_path.is_file() or json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
                raise SystemExit("该批次与当前运行配置不一致，请使用新目录")
            rows = (json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines() if line.strip())
            by_iid, _, conflicts = index_attempts(rows)
            if conflicts or set(by_iid) - set(iids):
                raise SystemExit("逐题记录有冲突或未知题号，停止续跑")
    done = {iid for iid, row in by_iid.items() if row.get("ok") is True}
    out.mkdir(parents=True, exist_ok=True)
    if args.preflight_only:
        return 0 if run_preflight(out) else 1
    if len(done) < len(iids) and not run_preflight(out):
        return 1
    (out / "bridge.json").write_text(json.dumps(bridge_config, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    import memguard
    memguard.watch()
    t0 = time.time(); n = 0
    n_request_failed = consecutive_request_failed = 0
    stop_reason = None
    with (
        rows_path.open("a" if args.resume else "x", encoding="utf-8") as f,
        BRIDGE["_state"]["embedding_cache"](out / "embedding-cache.sqlite3"),
    ):
        for idx, iid in enumerate(iids, 1):
            if iid in done: continue
            sp = struct_dir / (iid + ".json")
            if not sp.exists(): raise SystemExit("结构缺失: " + iid)
            structure = json.loads(sp.read_text(encoding="utf-8"))["structure"]
            task_start = time.monotonic()
            try:
                row = run_one(iid, structure, inputs[iid], out)
                row["ok"] = True
            except RequestOutcomeUnknown as exc:
                stop_reason = "request_outcome_unknown"
                row = {"instance_id": iid, "ok": False, "class": "request_failed",
                       "error": str(exc), "api_calls": BRIDGE["_state"]["drain"]()}
            except Exception as e:
                err = str(e)[:300]
                rate_limited = (isinstance(e, RateLimitExhausted)
                                or getattr(e, "status_code", getattr(e, "code", None)) == 429)
                cls = "request_failed" if rate_limited else "exec_failed"
                row = {"instance_id": iid, "ok": False, "class": cls, "error": err,
                       "api_calls": BRIDGE["_state"]["drain"]()}
            row.setdefault("wall_s", round(time.monotonic() - task_start, 3))
            row["embedding_calls"] = BRIDGE["_state"]["drain_embedding"]()
            f.write(json.dumps(row, ensure_ascii=False) + chr(10)); f.flush()
            by_iid[iid] = row
            n += 1
            del structure; gc.collect()
            if row.get("class") == "request_failed":
                n_request_failed += 1
                consecutive_request_failed += 1
            else:
                consecutive_request_failed = 0
            if stop_reason is None and request_failure_limit_reached(
                    n, n_request_failed, consecutive_request_failed):
                stop_reason = "quota_blocked"
            if stop_reason:
                print(f"[live] {iid} {stop_reason}, request failures {n_request_failed}/{n}", flush=True)
                break
            if idx % 10 == 0 or idx == len(iids):
                print("[live] %d/%d rss=%.0fMB ok=%s elapsed=%.1fs" % (idx, len(iids), rss_mb(), row.get("ok"), time.time()-t0), flush=True)
    (out / "live_summary.json").write_text(json.dumps({"n_written": n,
        "elapsed_s": round(time.time() - t0, 1),
        "n_ok": sum(r.get("ok") is True for r in by_iid.values()),
        "n_request_failed_this_invocation": n_request_failed,
        "stop_reason": stop_reason},
        ensure_ascii=False, indent=2), encoding="utf-8")
    if stop_reason:
        return 1
    print("LIVE_DONE n=" + str(n))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
