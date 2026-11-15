# -*- coding: utf-8 -*-
"""S2 适配层：data/ 只读快照 SQLite -> 作者 PROJECT_FILE_LOC/{iid}.json。

忠实性约束（G0）：
1. 叶子 {classes, functions, text} 由**作者自己的 parse_python_file()** 生成，不重写 AST。
2. 目录嵌套与 get_repo_structure.create_structure() 同构：顶层键为仓库名（见下）。
3. 作者 filter_none_python / filter_out_test_files / get_full_file_paths_... 能原样消费。
4. data/ 全程只读（mode=ro&immutable=1），不写 data/。
5. 逐题落盘 + --resume；每 10 题打印 RSS；不建全量大对象常驻。

顶层键的处理：create_structure() 的顶层是 repo basename（如 "astropy"），
其后是相对路径分段，叶子文件名是 .py 文件。本适配按 path 的 "/" 分段构造，
顶层用 repo_to_top_folder 映射（与作者 get_repo_structure.py 一致）。
"""
from __future__ import annotations
import argparse
import gc
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.config.paths import PATHS  # noqa: E402

UPSTREAM = ROOT / "baselines" / "agentless" / "upstream" / "5ce5888b9f149beaace393957a55ea8ee46c9f71"
sys.path.insert(0, str(UPSTREAM))
from get_repo_structure.get_repo_structure import parse_python_file  # noqa: E402
from agentless.util.preprocess_data import (  # noqa: E402
    filter_none_python, filter_out_test_files,
    get_full_file_paths_and_classes_and_functions, show_project_structure,
)

REPO_TOP = {
    "django/django": "django", "sphinx-doc/sphinx": "sphinx",
    "scikit-learn/scikit-learn": "scikit-learn", "sympy/sympy": "sympy",
    "pytest-dev/pytest": "pytest", "matplotlib/matplotlib": "matplotlib",
    "astropy/astropy": "astropy", "pydata/xarray": "xarray",
    "mwaskom/seaborn": "seaborn", "psf/requests": "requests",
    "pylint-dev/pylint": "pylint", "pallets/flask": "flask",
}


def rss_mb() -> float:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1048576.0
    except Exception:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def load_snapshot_map() -> dict:
    out = {}
    with PATHS.derived_snapshot_map.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            out[d["iid"]] = (d["snapshot_id"], d["repo"])
    return out


def build_structure(con, snapshot_id: str, repo: str) -> dict:
    structure = {}
    rows = con.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'", (snapshot_id,)
    ).fetchall()
    for path, pj in rows:
        try:
            payload = json.loads(pj)
        except Exception:
            continue
        content = payload.get("content") or ""
        if not content:
            continue
        parts = [p for p in path.split("/") if p and p != ".."]
        if not parts:
            continue
        # 作者 create_structure(): os.walk 的 relative_root 首段即仓库名，
        # 顶层键就是它本身，不再额外加一层。DB path 首段已是仓库名，
        # 与作者 v1.5 官方参考产物路径一致（如 astropy/io/fits/fitsrec.py）。
        # 2026-11-15 修正：此前 [top] + parts 会拼出 astropy/astropy/...，
        # 使 correct_file_paths() 全落空，属忠实性 bug。
        chain = parts
        cur = structure
        for seg in chain[:-1]:
            cur = cur.setdefault(seg, {})
        classes, funcs, text = parse_python_file(path, file_content=content)
        cur[chain[-1]] = {"classes": classes, "functions": funcs, "text": text}
    return structure


def validate(structure: dict, iid: str) -> dict:
    # 作者函数原样消费（在副本上做，不破坏交付结构）
    import copy
    probe = copy.deepcopy(structure)
    filter_none_python(probe)
    filter_out_test_files(probe)
    files, classes, functions = get_full_file_paths_and_classes_and_functions(probe)
    text = show_project_structure(probe)
    return {
        "iid": iid, "n_files": len(files), "n_classes": len(classes),
        "n_functions": len(functions), "structure_chars": len(text),
        "empty_structure": len(files) == 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    out = Path(args.outdir)
    struct_dir = out / "structures"
    struct_dir.mkdir(parents=True, exist_ok=True)
    rows_path = out / "adapt_rows.jsonl"

    missing = PATHS.missing()
    if missing:
        raise SystemExit("缺少必需路径: " + str(missing))

    smap = load_snapshot_map()
    lite = json.loads(PATHS.lite_ids_json.read_text(encoding="utf-8"))
    iids = lite["instance_ids"]
    if args.limit:
        iids = iids[: args.limit]

    done = set()
    if args.resume and rows_path.exists():
        with rows_path.open(encoding="utf-8") as f:
            for line in f:
                done.add(json.loads(line)["iid"])

    con = sqlite3.connect(PATHS.db, uri=True)
    t0 = time.time()
    n_ok = 0
    with rows_path.open("a" if args.resume else "w", encoding="utf-8") as rowsf:
        for idx, iid in enumerate(iids, 1):
            if iid in done:
                continue
            if iid not in smap:
                raise SystemExit("snapshot 映射缺 iid: " + iid)
            sid, repo = smap[iid]
            structure = build_structure(con, sid, repo)
            (struct_dir / (iid + ".json")).write_text(
                json.dumps({"structure": structure}, ensure_ascii=False), encoding="utf-8")
            stat = validate(structure, iid)
            if stat["empty_structure"]:
                raise SystemExit("空结构，停止: " + iid)
            stat["snapshot_id"] = sid
            stat["repo"] = repo
            rowsf.write(json.dumps(stat, ensure_ascii=False) + "\n")
            rowsf.flush()
            n_ok += 1
            del structure
            gc.collect()
            if idx % 10 == 0 or idx == len(iids):
                print(f"[adapt] {idx}/{len(iids)} rss={rss_mb():.0f}MB "
                      f"last_files={stat['n_files']} elapsed={time.time()-t0:.1f}s", flush=True)
    con.close()
    (out / "adapt_summary.json").write_text(
        json.dumps({"n_iids": len(iids), "n_written": n_ok,
                    "elapsed_s": round(time.time() - t0, 1)}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("ADAPT_OK n=" + str(n_ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
