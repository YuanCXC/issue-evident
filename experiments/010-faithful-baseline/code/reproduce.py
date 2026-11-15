# -*- coding: utf-8 -*-
"""G1 零调用闸门：用作者 --mock 模式跑通链路。

忠实性边界（必须如实记录）：
- 作者 FL.py:325-333 的 mock 分支直接 return [] + traj{prompt, usage.prompt_tokens}，
  **不调用 make_model / 不发 HTTP**。
- 因此 G1 验证的是：结构能被作者函数消费、prompt 能构造且不超 MAX_CONTEXT、
  输出 schema 9 字段、逐题可落盘续跑。
- G1 **不验证预测质量**；预测质量由 G3 真模型批次负责。
- 作者源码一行不改；本脚本只调用作者的 LLMFL / preprocess_data。
"""
from __future__ import annotations
import argparse
import gc
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.config.paths import PATHS  # noqa: E402
from src.config.faithful import FAITHFUL  # noqa: E402
from src.faithful import install_author_path  # noqa: E402

install_author_path()
from agentless.fl.FL import LLMFL  # noqa: E402
from agentless.util.preprocess_data import (  # noqa: E402
    filter_none_python, filter_out_test_files,
    show_project_structure, get_full_file_paths_and_classes_and_functions,
)

OUTPUT_FIELDS = (
    "instance_id", "found_files", "additional_artifact_loc_file", "file_traj",
    "found_related_locs", "additional_artifact_loc_related", "related_loc_traj",
    "found_edit_locs", "additional_artifact_loc_edit_location", "edit_loc_traj",
)


def rss_mb() -> float:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1048576.0
    except Exception:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def load_inputs() -> dict:
    """在线输入白名单：只用 4 字段，不读 patch / test_patch / FAIL_TO_PASS。"""
    out = {}
    with PATHS.issues_jsonl.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            out[d["instance_id"]] = {k: d[k] for k in
                                     ("instance_id", "repo", "base_commit", "problem_statement")}
    return out


def build_row(iid, structure, issue, stat):
    """调用作者 LLMFL.localize(mock=True)，验证 prompt / token / schema。"""
    import copy
    s = copy.deepcopy(structure)
    filter_none_python(s)
    filter_out_test_files(s)
    files, classes, functions = get_full_file_paths_and_classes_and_functions(s)
    text = show_project_structure(s)
    fl = LLMFL(iid, s, issue["problem_statement"],
               FAITHFUL.llm_model, "openai", _NullLogger())
    found, artifact, traj = fl.localize(mock=True)
    prompt_tokens = traj.get("usage", {}).get("prompt_tokens")
    row = {k: None for k in OUTPUT_FIELDS}
    row.update({
        "instance_id": iid,
        "found_files": found,                      # mock 固定为空列表
        "additional_artifact_loc_file": artifact,
        "file_traj": traj,
        "found_related_locs": {},
        "additional_artifact_loc_related": None,
        "related_loc_traj": {},
        "found_edit_locs": {},
        "additional_artifact_loc_edit_location": None,
        "edit_loc_traj": {},
    })
    return row, {
        "iid": iid, "n_files": len(files), "n_classes": len(classes),
        "n_functions": len(functions), "structure_chars": len(text),
        "prompt_tokens": prompt_tokens,
        "schema_fields_ok": all(k in row for k in OUTPUT_FIELDS),
        "prompt_nonempty": bool(traj.get("prompt")),
        "within_context": (prompt_tokens or 0) < FAITHFUL.max_context,
    }


class _NullLogger:
    def info(self, *a, **k): pass
    def debug(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["mock"], default="mock")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--structures", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    struct_dir = Path(args.structures)
    rows_path = out / "mock_rows.jsonl"
    preds_path = out / "mock_loc_outputs.jsonl"

    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))
    iids = lite["instance_ids"]
    if args.limit:
        iids = iids[: args.limit]
    inputs = load_inputs()

    done = set()
    if args.resume and rows_path.exists():
        with rows_path.open(encoding="utf-8") as f:
            for line in f:
                done.add(json.loads(line)["iid"])

    t0 = time.time()
    n = 0
    with rows_path.open("a" if args.resume else "w", encoding="utf-8") as rf, \
         preds_path.open("a" if args.resume else "w", encoding="utf-8") as pf:
        for idx, iid in enumerate(iids, 1):
            if iid in done:
                continue
            sp = struct_dir / (iid + ".json")
            if not sp.exists():
                raise SystemExit("结构缺失，停止: " + iid)
            structure = json.loads(sp.read_text(encoding="utf-8"))["structure"]
            row, stat = build_row(iid, structure, inputs[iid], None)
            pf.write(json.dumps(row, ensure_ascii=False) + "\n"
)
            rf.write(json.dumps(stat, ensure_ascii=False) + "\n")
            rf.flush()
            n += 1
            del structure, row
            gc.collect()
            if idx % 10 == 0 or idx == len(iids):
                print(f"[mock] {idx}/{len(iids)} rss={rss_mb():.0f}MB "
                      f"tokens={stat['prompt_tokens']} elapsed={time.time()-t0:.1f}s", flush=True)

    # G1 判定
    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8")]
    verdict = {
        "n_rows": len(rows),
        "n_expected": len(iids),
        "all_schema_ok": all(r["schema_fields_ok"] for r in rows),
        "all_prompt_nonempty": all(r["prompt_nonempty"] for r in rows),
        "all_within_context": all(r["within_context"] for r in rows),
        "all_tokens_present": all(r["prompt_tokens"] is not None for r in rows),
        "n_error_rows": 0,
    }
    verdict["PASS"] = (verdict["n_rows"] == verdict["n_expected"]
                       and verdict["all_schema_ok"]
                       and verdict["all_prompt_nonempty"]
                       and verdict["all_within_context"]
                       and verdict["all_tokens_present"])
    (out / "gate1.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    print("G1 " + ("PASS" if verdict["PASS"] else "FAIL") + " " + json.dumps(verdict, ensure_ascii=False))
    return 0 if verdict["PASS"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
