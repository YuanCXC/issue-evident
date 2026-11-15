# -*- coding: utf-8 -*-
"""src/faithful：忠实复现编排层。

这一层不重写作者算法，只做三件事：
1. 把冻结作者源码加入 sys.path（不修改其任何文件）。
2. 把 data/ 只读快照转成作者 PROJECT_FILE_LOC 结构（叶子由作者 parse_python_file 生成）。
3. 编排 S1–S5 与 G0–G3 闸门，逐题落盘、可断点续跑。
"""
from __future__ import annotations
import hashlib
import json
import os
import sys
from pathlib import Path

from ..config.faithful import FAITHFUL


def author_sys_path() -> list:
    """返回必须加入 sys.path 的路径：作者源码 + vendored 依赖。"""
    out = [str(FAITHFUL.upstream)]
    if FAITHFUL.vendored_deps.exists():
        out.append(str(FAITHFUL.vendored_deps))
    return out


def install_author_path() -> None:
    for p in author_sys_path():
        if p not in sys.path:
            sys.path.insert(0, p)


def verify_frozen_source() -> dict:
    """G0 前半：逐文件 sha256 与 source.json 比对。"""
    up = FAITHFUL.upstream
    manifest = json.loads((up / "source.json").read_text(encoding="utf-8"))
    bad = []
    for f in manifest["files"]:
        p = up / f["path"]
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest != f["sha256"]:
            bad.append(f["path"])
    return {"commit": manifest["commit"], "n_files": len(manifest["files"]),
            "mismatch": bad, "pass": not bad}


def stage_diff() -> list:
    """G0 逐阶段差异表：每行标源码行号，与 README_swebench 命令对齐。"""
    return [
        {"stage": "file_level", "src": "agentless/fl/FL.py:313; agentless/fl/localize.py:139-150",
         "params": "temperature=0, num_samples=1, <=5 files"},
        {"stage": "filter_test", "src": "agentless/fl/localize.py:127-128",
         "params": "filter_none_python + filter_out_test_files (结构层)"},
        {"stage": "irrelevant", "src": "agentless/fl/FL.py:246; agentless/fl/localize.py:61-72",
         "params": "--irrelevant"},
        {"stage": "retrieve", "src": "agentless/fl/retrieve.py:61-74; agentless/fl/Index.py:64-90",
         "params": "index_type=simple, filter_type=given_files, chunk_size=512, chunk_overlap=0"},
        {"stage": "combine", "src": "agentless/fl/combine.py:24-41",
         "params": "per-source combine_top_n=5 -> Counter.most_common() 投票，模型票先插（beta native.py:174）"},
        {"stage": "structure_inject", "src": "agentless/util/preprocess_data.py:648-663",
         "params": "PROJECT_FILE_LOC/{iid}.json -> d['structure']，不 git clone"},
        {"stage": "related_level", "src": "agentless/fl/localize.py:171-215; agentless/fl/FL.py:363-460",
         "params": "related_top_n=3 文件窗口, --compress --compress_assign 30/10/10, temp 0->1 重试<=5"},
        {"stage": "over_budget", "src": "agentless/fl/FL.py:402-418",
         "params": "MAX_CONTEXT_LENGTH=128000，从尾部逐文件丢弃"},
        {"stage": "output", "src": "agentless/fl/localize.py:78-90",
         "params": "9 字段（格式参考 README_swebench.md Structure of loc_outputs.jsonl）"},
    ]
