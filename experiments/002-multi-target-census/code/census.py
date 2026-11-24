#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Q1 多目标数量普查：gold patch -> 符号目标集合，按 §2.2 / §2.3 冻结口径统计。

只读：
  - data/原始数据/repository_runtime_benchmark.sqlite3  (mode=ro&immutable=1)
  - data/原始数据/SWE-bench/jsonl/test.jsonl            (只取 instance_id/repo/base_commit/patch)
  - data/处理数据/公开基准/swebenchlitevalidated.json    (只取 instance_id)

patch 只作**评测标签**，不作方法输入；test_patch / FAIL_TO_PASS / PASS_TO_PASS 一律不读取。

产物（默认 --outdir runs/early-probes/002/20261108T0117-mtcensus）：
  labels_lite300.jsonl, labels_full2294.jsonl, q1_summary.json

口径（预注册 §2.2 / §2.3，冻结，不得在本脚本内改动）：
  S1 主口径  每 hunk 取行数最小命中 symbol，并列全收
  S2 全收    与 hunk 有交集的全部 function/method
  S3 去嵌套  S2 中去掉「严格包含同集合内另一单元」的外层单元（保留最内层，
             与 §2.3 所述目的「更接近实际改到的最内层代码」一致）；
             字面读法另存 S3_literal，仅作敏感度对照
  S4 顶层    每个 path 只保留最外层 function/method（由该 path 的 S2 单元集生成）；
             另存由 S1 集生成的 S4_from_S1 作对照
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(r"E:\Code_Personal\Subject\evident")
DB_PATH = ROOT / "data" / "原始数据" / "repository_runtime_benchmark.sqlite3"
TEST_JSONL = ROOT / "data" / "原始数据" / "SWE-bench" / "jsonl" / "test.jsonl"
LITE_JSON = ROOT / "data" / "处理数据" / "公开基准" / "swebenchlitevalidated.json"
DEFAULT_OUT = ROOT / "runs" / "002" / "20261108T0117-mtcensus"

RE_DIFF = re.compile(r"^diff --git a/(\S+) b/(\S+)$")
RE_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
RE_MINUS = re.compile(r"^--- (.+)$")
RE_PLUS = re.compile(r"^\+\+\+ (.+)$")


# ---------------------------------------------------------------- patch 解析
def parse_patch(patch: str) -> list[dict]:
    """把一个 gold patch 拆成文件段 + hunk 旧侧行区间。

    返回 [{path, kind, old_side_present, hunks:[{old_start, old_len, new_start, new_len}]}]
    kind ∈ {normal, new, deleted}；new 段无旧侧内容（base 快照里没有该文件）。
    """
    sections: list[dict] = []
    cur: dict | None = None
    for line in patch.split("\n"):
        m = RE_DIFF.match(line)
        if m:
            cur = {
                "a_path": m.group(1),
                "b_path": m.group(2),
                "minus": None,
                "plus": None,
                "new_file_mode": False,
                "deleted_file_mode": False,
                "hunks": [],
            }
            sections.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur["new_file_mode"] = True
            continue
        if line.startswith("deleted file mode"):
            cur["deleted_file_mode"] = True
            continue
        m = RE_MINUS.match(line)
        if m and cur["minus"] is None:
            cur["minus"] = m.group(1).strip()
            continue
        m = RE_PLUS.match(line)
        if m and cur["plus"] is None:
            cur["plus"] = m.group(1).strip()
            continue
        m = RE_HUNK.match(line)
        if m:
            cur["hunks"].append(
                {
                    "old_start": int(m.group(1)),
                    "old_len": int(m.group(2)) if m.group(2) is not None else 1,
                    "new_start": int(m.group(3)),
                    "new_len": int(m.group(4)) if m.group(4) is not None else 1,
                }
            )

    out = []
    for s in sections:
        minus, plus = s["minus"], s["plus"]
        is_new = minus == "/dev/null" or s["new_file_mode"]
        is_del = plus == "/dev/null" or s["deleted_file_mode"]
        if is_new and is_del:  # 理论上不出现；保守按 new 处理并留痕
            kind = "new"
        elif is_new:
            kind = "new"
        elif is_del:
            kind = "deleted"
        else:
            kind = "normal"
        # 旧侧路径：优先 --- 行；new 段没有旧侧
        if minus and minus != "/dev/null":
            path = minus[2:] if minus.startswith("a/") else minus
        elif not is_new:
            path = s["a_path"]
        else:
            path = s["b_path"]
        out.append(
            {
                "path": path,
                "kind": kind,
                "old_side_present": not is_new,
                "hunks": s["hunks"],
            }
        )
    return out


# ---------------------------------------------------------------- 快照取数
def open_db() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro&immutable=1", uri=True)
    con.execute("PRAGMA cache_size=-262144")  # 256 MiB
    return con


def load_snapshot_map(con: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """(repo, base_commit) -> snapshot_id。snapshots 只有 2174 行，全表扫一次即可。"""
    cur = con.execute("SELECT repo, base_commit, snapshot_id FROM snapshots")
    return {(repo, commit): sid for repo, commit, sid in cur}


def fetch_file_versions(con, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """{(snapshot_id, path): file_version_id}，按 snapshot 分组做 IN 点查。"""
    by_sid: dict[str, list[str]] = defaultdict(list)
    for sid, path in pairs:
        by_sid[sid].append(path)
    out: dict[tuple[str, str], str] = {}
    for sid, paths in by_sid.items():
        paths = sorted(set(paths))
        CH = 400
        for i in range(0, len(paths), CH):
            chunk = paths[i : i + CH]
            sql = (
                "SELECT path, file_version_id FROM snapshot_file_memberships "
                "WHERE snapshot_id=? AND path IN (%s)" % ",".join("?" * len(chunk))
            )
            for path, fv in con.execute(sql, [sid, *chunk]):
                out[(sid, path)] = fv
    return out


def fetch_file_meta(con, fv_ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    CH = 400
    for i in range(0, len(fv_ids), CH):
        chunk = fv_ids[i : i + CH]
        sql = (
            "SELECT file_version_id, path, status, "
            "json_extract(payload_json,'$.extraction.status'), "
            "json_extract(payload_json,'$.extraction.parser'), "
            "json_extract(payload_json,'$.line_count'), "
            "json_extract(payload_json,'$.language') "
            "FROM file_versions WHERE file_version_id IN (%s)" % ",".join("?" * len(chunk))
        )
        for fv, path, status, ex_status, ex_parser, line_count, lang in con.execute(sql, chunk):
            out[fv] = {
                "path": path,
                "fv_status": status,
                "extraction_status": ex_status,
                "extraction_parser": ex_parser,
                "line_count": line_count,
                "language": lang,
            }
    return out


def fetch_units(con, fv_ids: list[str]) -> tuple[dict[str, list], dict[str, list]]:
    """返回 (function/method 单元, class 单元)；单元形如 (qualified_name, start, end)。"""
    fm: dict[str, list] = defaultdict(list)
    cls: dict[str, list] = defaultdict(list)
    CH = 200
    for i in range(0, len(fv_ids), CH):
        chunk = fv_ids[i : i + CH]
        sql = (
            "SELECT file_version_id, unit_type, "
            "json_extract(payload_json,'$.qualified_name'), "
            "json_extract(payload_json,'$.start_line'), "
            "json_extract(payload_json,'$.end_line') "
            "FROM evidence_units WHERE file_version_id IN (%s) "
            "AND unit_type IN ('function','method','class')" % ",".join("?" * len(chunk))
        )
        for fv, ut, qn, sl, el in con.execute(sql, chunk):
            if qn is None or sl is None or el is None:
                continue
            rec = (qn, int(sl), int(el))
            (fm if ut in ("function", "method") else cls)[fv].append(rec)
    # 同一版本内按行区间排序，便于阅读
    for d in (fm, cls):
        for fv in d:
            d[fv].sort(key=lambda r: (r[1], r[2], r[0]))
    return fm, cls


# ---------------------------------------------------------------- 口径计算
def hit(u_start: int, u_end: int, s: int, e: int) -> bool:
    """§2.2 规则 2：区间有交集（1 基闭区间）。"""
    return not (u_end < s or u_start > e)


def contains_outer(u: tuple, other: tuple) -> bool:
    """u 是否严格包含 other（同 path 内）。单元形如 (path, qualified_name, start, end)。"""
    _, _, s1, e1 = u
    _, _, s2, e2 = other
    return s2 >= s1 and e2 <= e1 and (s2, e2) != (s1, e1)


def compute_task(
    task: dict,
    sections: list[dict],
    snapshot_id: str | None,
    fv_map: dict[tuple[str, str], str],
    fv_meta: dict[str, dict],
    units_fm: dict[str, list],
    units_cls: dict[str, list],
) -> dict:
    gold_files = []
    hunk_records = []
    unmappable = []
    class_fallback = []
    s1_units: list[tuple] = []  # (path, qname, start, end)
    s2_units: list[tuple] = []
    n_ties = 0
    n_new_sections = 0
    n_deleted_sections = 0
    n_new_file_hunks = 0
    n_empty_interval_hunks = 0
    n_deleted_hunks_assigned = 0
    new_section_paths = []
    deleted_section_paths = []

    for sec in sections:
        path, kind, hunks = sec["path"], sec["kind"], sec["hunks"]
        fv = fv_map.get((snapshot_id, path)) if snapshot_id else None
        meta = fv_meta.get(fv) if fv else None
        fm = units_fm.get(fv, []) if fv else []
        cl = units_cls.get(fv, []) if fv else []

        if kind == "new":
            n_new_sections += 1
            new_section_paths.append(path)
        if kind == "deleted":
            n_deleted_sections += 1
            deleted_section_paths.append(path)

        gold_files.append(
            {
                "path": path,
                "kind": kind,
                "in_snapshot": fv is not None,
                "file_version_id": fv,
                "extraction_status": meta["extraction_status"] if meta else None,
                "extraction_parser": meta["extraction_parser"] if meta else None,
                "fv_status": meta["fv_status"] if meta else None,
                "line_count": meta["line_count"] if meta else None,
                "language": meta["language"] if meta else None,
                "n_units_function_method": len(fm),
                "n_units_class": len(cl),
                "n_hunks": len(hunks),
            }
        )

        for h in hunks:
            s = h["old_start"]
            e = s + h["old_len"] - 1
            rec = {
                "path": path,
                "kind": kind,
                "old_start": s,
                "old_len": h["old_len"],
            }
            # 新增文件：§2.2 规则 1-2 只在「该文件在 base 快照中的单元」上求交集；
            # 新增文件在 base 快照里不存在，旧侧 0 行，故显式记为不可映射（单独 reason 计数，
            # 不与「模块级改动」混同）。这不是静默丢弃：题级 n_new_file_sections / 路径都落盘。
            if not sec["old_side_present"]:
                rec.update({"assigned_S1": [], "n_hits_fm": 0, "n_hits_cls": 0, "tie": False})
                hunk_records.append(rec)
                unmappable.append(
                    {"path": path, "old_start": s, "old_len": h["old_len"], "reason": "new_file_no_base_version"}
                )
                n_new_file_hunks += 1
                continue
            # 纯插入（old_len=0，旧侧区间为空）：按 §2.2 字面，空区间与任何单元都无交集
            if h["old_len"] == 0:
                rec.update({"assigned_S1": [], "n_hits_fm": 0, "n_hits_cls": 0, "tie": False})
                hunk_records.append(rec)
                unmappable.append(
                    {"path": path, "old_start": s, "old_len": 0, "reason": "empty_old_interval"}
                )
                n_empty_interval_hunks += 1
                continue
            if fv is None:
                rec.update({"assigned_S1": [], "n_hits_fm": 0, "n_hits_cls": 0, "tie": False})
                hunk_records.append(rec)
                unmappable.append(
                    {"path": path, "old_start": s, "old_len": h["old_len"], "reason": "file_not_in_snapshot"}
                )
                continue

            hits = [u for u in fm if hit(u[1], u[2], s, e)]
            rec["n_hits_fm"] = len(hits)
            rec["n_hits_cls"] = sum(1 for u in cl if hit(u[1], u[2], s, e))

            if hits:
                min_len = min(u[2] - u[1] + 1 for u in hits)
                picked = [u for u in hits if u[2] - u[1] + 1 == min_len]
                rec["tie"] = len(picked) > 1
                if len(picked) > 1:
                    n_ties += 1
                # 整文件删除段的 hunk 覆盖全文，min-length 规则会退化为"挑文件里最短的函数"，
                # 属于 §2.2 规则 3 的已知低估/歪曲场景 -> 单独计数留痕（不改口径）
                if kind == "deleted":
                    n_deleted_hunks_assigned += 1
                rec["assigned_S1"] = [[path, u[0], u[1], u[2]] for u in picked]
                s1_units.extend((path, u[0], u[1], u[2]) for u in picked)
                s2_units.extend((path, u[0], u[1], u[2]) for u in hits)
            else:
                rec["assigned_S1"] = []
                if rec["n_hits_cls"] > 0:
                    ch = [(u[0], u[1], u[2]) for u in cl if hit(u[1], u[2], s, e)]
                    class_fallback.append(
                        {
                            "path": path,
                            "old_start": s,
                            "old_len": h["old_len"],
                            "classes": [u[0] for u in ch],
                        }
                    )
                else:
                    unmappable.append(
                        {"path": path, "old_start": s, "old_len": h["old_len"], "reason": "no_unit_hit"}
                    )
            hunk_records.append(rec)

    # ---- S1：按 (path, qualified_name) 去重
    s1_keys = {(p, q) for p, q, _, _ in s1_units}
    s2_keys_raw = {(p, q) for p, q, _, _ in s2_units}
    # 同一个单元被多个 hunk 命中造成的重复计数（去重前 - 去重后，按完整行区间算）
    repeated_across_hunks = len(s2_units) - len({(p, q, a, b) for p, q, a, b in s2_units})
    # 同 (path, qualified_name) 对应多个不同行区间 -> 冻结去重键把多个真实不同的函数并成 1 个
    _q2ranges: dict[tuple[str, str], set] = defaultdict(set)
    for p, q, a, b in {(p, q, a, b) for p, q, a, b in s2_units}:
        _q2ranges[(p, q)].add((a, b))
    qname_collisions = sum(len(v) - 1 for v in _q2ranges.values() if len(v) > 1)

    # ---- S3 去嵌套：S2 去掉「严格包含同集合内另一单元」的外层单元 -> 保留最内层。
    # 依据：§2.3 给 S3 的目的写的是「更接近『实际改到的最内层代码』」，故取"保留最内层"读法。
    # 但 §2.3 的措辞（去掉「被同集合内另一单元严格包含」的外层单元）尚有第二种读法，
    # 故同时算 S3_literal（字面读法：只去掉既包含别的单元、又被别的单元包含的中间层）与
    # S4_from_S2（同集合内只保留最外层），三者并列报告，避免口径选择影响结论。
    s3_keys = set()          # 保留最内层
    s3lit_keys = set()       # 字面：去掉"中间层"（既被包含又包含别人）
    s4_keys = set()          # 保留最外层（每个 path 内，基于该 path 的 S2 单元集）
    by_path_s2: dict[str, list[tuple]] = defaultdict(list)
    for u in {(p, q, a, b) for p, q, a, b in s2_units}:
        by_path_s2[u[0]].append(u)
    for path, us in by_path_s2.items():
        for u in us:
            outer = any(contains_outer(u, other) for other in us if other is not u)   # u 含别人
            inner = any(contains_outer(other, u) for other in us if other is not u)   # u 被别人含
            if not outer:            # 最内层 -> S3 保留
                s3_keys.add((path, u[1]))
            if not (outer and inner):  # 去掉中间层 -> S3_literal 保留
                s3lit_keys.add((path, u[1]))
            if not inner:            # 最外层 -> S4 保留
                s4_keys.add((path, u[1]))
    s3_keys.discard(None)
    s3lit_keys.discard(None)
    s4_keys.discard(None)

    # ---- S4_from_S1：基于 S1 集
    by_path_s1: dict[str, list[tuple]] = defaultdict(list)
    for u in {(p, q, a, b) for p, q, a, b in s1_units}:
        by_path_s1[u[0]].append(u)
    s4s1_keys = set()
    for path, us in by_path_s1.items():
        for u in us:
            if not any(contains_outer(other, u) for other in us if other is not u):
                s4s1_keys.add((path, u[1]))
    # S1 集本身若全为嵌套，S4_from_S1 可能为空 -> 记 0

    ext_status = Counter(f["extraction_status"] for f in gold_files if f["in_snapshot"])

    return {
        "iid": task["iid"],
        "repo": task["repo"],
        "base_commit": task["base_commit"],
        "snapshot_id": snapshot_id,
        "snapshot_available": snapshot_id is not None,
        "n_gold_files": len({f["path"] for f in gold_files}),
        "n_new_file_sections": n_new_sections,
        "n_deleted_file_sections": n_deleted_sections,
        "new_file_paths": new_section_paths,
        "deleted_file_paths": deleted_section_paths,
        "n_hunks": len(hunk_records),
        "n_hunks_new_file": n_new_file_hunks,
        "n_hunks_empty_old_interval": n_empty_interval_hunks,
        "n_hunks_deleted_file_assigned": n_deleted_hunks_assigned,
        "n_hunks_unmappable": len(unmappable),
        "n_hunks_class_fallback": len(class_fallback),
        "n_hunks_s1_assigned": sum(1 for r in hunk_records if r.get("assigned_S1")),
        "n_s1_tie_hunks": n_ties,
        "m": {
            "S1": len(s1_keys),
            "S2": len(s2_keys_raw),
            "S3": len(s3_keys),
            "S3_literal": len(s3lit_keys),
            "S4": len(s4_keys),
            "S4_from_S1": len(s4s1_keys),
        },
        "targets": {
            "S1": sorted([p, q] for p, q in s1_keys),
            "S2": sorted([p, q] for p, q in s2_keys_raw),
            "S3": sorted([p, q] for p, q in s3_keys),
            "S4": sorted([p, q] for p, q in s4_keys),
        },
        "extraction_status_of_gold_files": dict(sorted(ext_status.items())),
        "gold_files": gold_files,
        "hunks": hunk_records,
        "unmappable": unmappable,
        "class_fallback": class_fallback,
        "n_units_s1_raw": len(s1_units),
        "n_repeated_unit_hits": repeated_across_hunks,
        "n_qname_collisions": qname_collisions,
    }


# ---------------------------------------------------------------- 汇总
def bucket(m: int) -> str:
    return "0" if m == 0 else "1" if m == 1 else "2" if m == 2 else "3" if m == 3 else "4+"


def dist(labels: list[dict], key: str) -> dict:
    c = Counter(bucket(lb["m"][key]) for lb in labels)
    n = len(labels)
    return {
        "counts": {b: c.get(b, 0) for b in ("0", "1", "2", "3", "4+")},
        "share": {b: round(c.get(b, 0) / n, 4) if n else 0.0 for b in ("0", "1", "2", "3", "4+")},
        "n": n,
    }


def mean(xs: list[int]) -> float:
    return round(sum(xs) / len(xs), 3) if xs else 0.0


def quantiles(xs: list[int]) -> dict:
    if not xs:
        return {}
    s = sorted(xs)

    def q(p):
        idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
        return s[idx]

    return {"min": s[0], "p25": q(0.25), "p50": q(0.5), "p75": q(0.75), "p90": q(0.9), "max": s[-1]}


def summarize(labels: list[dict], name: str, elapsed_s: float) -> dict:
    n = len(labels)
    s1 = [lb["m"]["S1"] for lb in labels]
    multi_file = [lb for lb in labels if lb["n_gold_files"] >= 2]
    single_file = [lb for lb in labels if lb["n_gold_files"] == 1]
    multi_fn_s1 = [lb for lb in labels if lb["m"]["S1"] >= 2]

    per_repo = {}
    for repo in sorted({lb["repo"] for lb in labels}):
        sub = [lb for lb in labels if lb["repo"] == repo]
        per_repo[repo] = {
            "n": len(sub),
            "S1_dist": dist(sub, "S1")["counts"],
            "S1_mean": mean([lb["m"]["S1"] for lb in sub]),
            "multi_file_n": sum(1 for lb in sub if lb["n_gold_files"] >= 2),
        }

    # S1 与其他口径的逐题差值
    def delta(key):
        d = [lb["m"][key] - lb["m"]["S1"] for lb in labels]
        c = Counter(d)
        return {
            "mean_delta_vs_S1": mean(d),
            "n_lt": sum(1 for x in d if x < 0),
            "n_eq": sum(1 for x in d if x == 0),
            "n_gt": sum(1 for x in d if x > 0),
            "delta_hist": {str(k): c[k] for k in sorted(c) if abs(k) <= 5},
        }

    unmappable_tasks = [lb for lb in labels if lb["n_hunks_unmappable"] > 0]
    class_fb_tasks = [lb for lb in labels if lb["n_hunks_class_fallback"] > 0]
    zero_tasks = [lb for lb in labels if lb["m"]["S1"] == 0]
    zero_with_class_fb = [lb for lb in zero_tasks if lb["n_hunks_class_fallback"] > 0]
    zero_with_unmappable = [lb for lb in zero_tasks if lb["n_hunks_unmappable"] > 0]

    ext_all = Counter()
    for lb in labels:
        for k, v in lb["extraction_status_of_gold_files"].items():
            ext_all[k] += v

    return {
        "sample": name,
        "n_tasks": n,
        "elapsed_s": round(elapsed_s, 2),
        "snapshot_availability": {
            "available": sum(1 for lb in labels if lb["snapshot_available"]),
            "missing": sum(1 for lb in labels if not lb["snapshot_available"]),
            "rate": round(sum(1 for lb in labels if lb["snapshot_available"]) / n, 4) if n else 0.0,
        },
        "S1_main_distribution": dist(labels, "S1"),
        "S2_distribution": dist(labels, "S2"),
        "S3_distribution": dist(labels, "S3"),
        "S3_literal_distribution": dist(labels, "S3_literal"),
        "S4_distribution": dist(labels, "S4"),
        "S4_from_S1_distribution": dist(labels, "S4_from_S1"),
        "m_S1_stats": {
            "mean": mean(s1),
            "median": quantiles(s1)["p50"] if s1 else 0,
            "quantiles": quantiles(s1),
            "sum": sum(s1),
            "n_m0": sum(1 for x in s1 if x == 0),
            "n_m1": sum(1 for x in s1 if x == 1),
            "n_m_ge2": sum(1 for x in s1 if x >= 2),
        },
        "variance_vs_S1": {k: delta(k) for k in ("S2", "S3", "S3_literal", "S4", "S4_from_S1")},
        "multi_file_layer": {
            "n_multi_file": len(multi_file),
            "n_single_file": len(single_file),
            "multi_file_S1_dist": dist(multi_file, "S1")["counts"] if multi_file else {},
            "multi_file_S1_mean": mean([lb["m"]["S1"] for lb in multi_file]),
            "multi_file_S1_median": quantiles([lb["m"]["S1"] for lb in multi_file]).get("p50", 0),
            "single_file_S1_dist": dist(single_file, "S1")["counts"] if single_file else {},
            "single_file_S1_mean": mean([lb["m"]["S1"] for lb in single_file]),
            "n_multi_function_S1": len(multi_fn_s1),
        },
        "per_repo": per_repo,
        "edge_cases": {
            "tasks_with_new_file_sections": sum(1 for lb in labels if lb["n_new_file_sections"] > 0),
            "new_file_sections_total": sum(lb["n_new_file_sections"] for lb in labels),
            "tasks_with_deleted_file_sections": sum(1 for lb in labels if lb["n_deleted_file_sections"] > 0),
            "deleted_file_sections_total": sum(lb["n_deleted_file_sections"] for lb in labels),
            "tasks_with_both_new_and_deleted": sum(
                1 for lb in labels if lb["n_new_file_sections"] > 0 and lb["n_deleted_file_sections"] > 0
            ),
            "deleted_file_tasks": [
                {"iid": lb["iid"], "paths": lb["deleted_file_paths"]}
                for lb in labels
                if lb["n_deleted_file_sections"] > 0
            ],
            "new_file_tasks": [
                {"iid": lb["iid"], "paths": lb["new_file_paths"]}
                for lb in labels
                if lb["n_new_file_sections"] > 0
            ],
            "hunks_new_file_total": sum(lb["n_hunks_new_file"] for lb in labels),
            "hunks_empty_old_interval_total": sum(lb["n_hunks_empty_old_interval"] for lb in labels),
            "hunks_unmappable_total": sum(lb["n_hunks_unmappable"] for lb in labels),
            "tasks_with_unmappable_hunk": len(unmappable_tasks),
            "hunk_unmappable_reason": dict(
                Counter(u["reason"] for lb in labels for u in lb["unmappable"])
            ),
            "hunks_class_fallback_total": sum(lb["n_hunks_class_fallback"] for lb in labels),
            "tasks_with_class_fallback": len(class_fb_tasks),
            "hunks_total": sum(lb["n_hunks"] for lb in labels),
            "hunks_s1_assigned_total": sum(lb["n_hunks_s1_assigned"] for lb in labels),
            "s1_tie_hunks_total": sum(lb["n_s1_tie_hunks"] for lb in labels),
            "repeated_unit_hits_total": sum(lb["n_repeated_unit_hits"] for lb in labels),
            "qname_collisions_total": sum(lb["n_qname_collisions"] for lb in labels),
            "tasks_with_qname_collision": sum(1 for lb in labels if lb["n_qname_collisions"] > 0),
            "hunks_deleted_file_assigned_total": sum(
                lb["n_hunks_deleted_file_assigned"] for lb in labels
            ),
            "m0_tasks": len(zero_tasks),
            "m0_tasks_with_class_fallback": len(zero_with_class_fb),
            "m0_tasks_with_unmappable_hunk": len(zero_with_unmappable),
            "m0_iids": sorted(lb["iid"] for lb in zero_tasks),
        },
        "gold_file_extraction_status": dict(sorted(ext_all.items())),
        "gold_file_extraction_status_share": {
            k: round(v / sum(ext_all.values()), 4) for k, v in sorted(ext_all.items())
        }
        if ext_all
        else {},
    }


# ---------------------------------------------------------------- 主流程
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default=str(DEFAULT_OUT))
    ap.add_argument("--sample", type=int, default=0, help=">0 时只对前 N 题打印中间结果做人工核对")
    ap.add_argument("--iids", nargs="*", default=None, help="指定 instance_id 做抽样")
    args = ap.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    t_start = time.time()

    # 1) 只取标签必需的 4 个字段（不读 test_patch / FAIL_TO_PASS / PASS_TO_PASS）
    tasks: list[dict] = []
    with TEST_JSONL.open(encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            tasks.append(
                {
                    "iid": r["instance_id"],
                    "repo": r["repo"],
                    "base_commit": r["base_commit"],
                    "patch": r["patch"] or "",
                }
            )
    lite_ids = [t["instance_id"] for t in json.loads(LITE_JSON.read_text(encoding="utf-8"))["tasks"]]
    t_load = time.time()

    # 2) 快照映射（全表扫一次，2174 行）
    con = open_db()
    snap = load_snapshot_map(con)

    # 3) 解析 patch，收集需要的 (snapshot_id, path)
    parsed: dict[str, list[dict]] = {}
    pairs: set[tuple[str, str]] = set()
    for tk in tasks:
        secs = parse_patch(tk["patch"])
        parsed[tk["iid"]] = secs
        sid = snap.get((tk["repo"], tk["base_commit"]))
        if sid is None:
            continue
        for s in secs:
            if s["old_side_present"]:
                pairs.add((sid, s["path"]))
    t_parse = time.time()

    # 4) 批量取 file_version_id / 元数据 / 单元
    fv_map = fetch_file_versions(con, sorted(pairs))
    fv_ids = sorted(set(fv_map.values()))
    fv_meta = fetch_file_meta(con, fv_ids)
    units_fm, units_cls = fetch_units(con, fv_ids)
    t_fetch = time.time()
    con.close()

    # 5) 逐题计算
    results: list[dict] = []
    for tk in tasks:
        sid = snap.get((tk["repo"], tk["base_commit"]))
        results.append(
            compute_task(tk, parsed[tk["iid"]], sid, fv_map, fv_meta, units_fm, units_cls)
        )
    t_calc = time.time()

    by_iid = {r["iid"]: r for r in results}

    # 抽样人工核对模式
    if args.sample > 0 or args.iids:
        sel = args.iids if args.iids else [r["iid"] for r in results[: args.sample]]
        for iid in sel:
            r = by_iid[iid]
            print("=" * 100)
            print(f"{iid}  repo={r['repo']}  files={r['n_gold_files']}  hunks={r['n_hunks']}  "
                  f"m_S1={r['m']['S1']} S2={r['m']['S2']} S3={r['m']['S3']} S4={r['m']['S4']}")
            print(f"  snapshot={r['snapshot_id']}  extraction={r['extraction_status_of_gold_files']}")
            for gf in r["gold_files"]:
                print(f"  FILE {gf['path']} kind={gf['kind']} in_snap={gf['in_snapshot']} "
                      f"units_fm={gf['n_units_function_method']} units_cls={gf['n_units_class']} "
                      f"extract={gf['extraction_status']}")
            for h in r["hunks"]:
                a = " | ".join(f"{x[1]}[{x[2]}-{x[3]}]" for x in h["assigned_S1"]) or "<none>"
                print(f"    HUNK {h['path']} old[{h['old_start']}..{h['old_start'] + h['old_len'] - 1}] "
                      f"hits_fm={h.get('n_hits_fm')} hits_cls={h.get('n_hits_cls')} tie={h.get('tie')} -> {a}")
            for u in r["unmappable"]:
                print(f"    UNMAPPABLE {u['path']} old[{u['old_start']}..] reason={u['reason']}")
            for u in r["class_fallback"]:
                print(f"    CLASS-FALLBACK {u['path']} old[{u['old_start']}..] classes={u['classes']}")
            print(f"  S1 targets: {r['targets']['S1']}")
        return

    # 6) 落盘
    lite_set = set(lite_ids)
    lite_labels = [r for r in results if r["iid"] in lite_set]
    full_labels = results
    missing_lite = [i for i in lite_ids if i not in by_iid]

    # 计时按样本归属大致拆分：解析/取数是一次性成本，两样本共用
    def write_jsonl(path: Path, rows: list[dict]) -> None:
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")

    write_jsonl(outdir / "labels_full2294.jsonl", full_labels)
    write_jsonl(outdir / "labels_lite300.jsonl", lite_labels)
    t_write = time.time()

    # 汇总从落盘标签重算，保证可复现
    def read_jsonl(path: Path) -> list[dict]:
        with path.open(encoding="utf-8") as fh:
            return [json.loads(l) for l in fh]

    full_re = read_jsonl(outdir / "labels_full2294.jsonl")
    lite_re = read_jsonl(outdir / "labels_lite300.jsonl")

    total = t_write - t_start
    summary = {
        "experiment": "002 Q1 多目标数量普查",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "frozen_definitions": {
            "mapping_rule": "README §2.2：每 hunk 取行数最小命中 function/method，并列全收；"
                            "无 function/method 命中时退化类级兜底（不计入 m）；"
                            "无任何单元命中记无法映射（不计入 m）",
            "S1": "主口径：最小命中符号，并列全收",
            "S2": "全收：与 hunk 有交集的全部 function/method",
            "S3": "去嵌套：S2 去掉严格包含同集合内另一单元的外层（保留最内层）",
            "S3_literal": "S3 的字面读法（只去掉既是内层又是外层的中间单元），仅作敏感度对照",
            "S4": "顶层：每个 path 只保留最外层 function/method（由该 path 的 S2 集生成）",
            "S4_from_S1": "对照：由 S1 集生成的顶层口径",
            "dedup_key": "(path, qualified_name)",
            "buckets": "m=0/1/2/3/4+",
        },
        "lineage": {
            "db": str(DB_PATH),
            "db_mode": "ro&immutable=1",
            "task_table": str(TEST_JSONL),
            "lite_list": str(LITE_JSON),
            "label_source": "patch 字段（仅作评测标签，未作方法输入）",
            "not_read": ["test_patch", "FAIL_TO_PASS", "PASS_TO_PASS"],
            "snapshots_total_in_db": len(snap),
            "distinct_gold_paths_looked_up": len(pairs),
            "distinct_file_versions": len(fv_ids),
        },
        "timing_s": {
            "load_tasks": round(t_load - t_start, 2),
            "parse_patches": round(t_parse - t_load, 2),
            "db_fetch": round(t_fetch - t_parse, 2),
            "compute": round(t_calc - t_fetch, 2),
            "write_labels": round(t_write - t_calc, 2),
            "total_wall": round(total, 2),
        },
        "outputs": {
            "labels_full2294": {"path": str(outdir / "labels_full2294.jsonl"), "lines": len(full_re)},
            "labels_lite300": {"path": str(outdir / "labels_lite300.jsonl"), "lines": len(lite_re)},
        },
        "consistency": {
            "lite_ids_in_test_jsonl": len(lite_ids) - len(missing_lite),
            "lite_missing_from_test_jsonl": missing_lite,
            "labels_full2294_equals_input": len(full_re) == len(tasks),
            "labels_lite300_equals_lite_list": len(lite_re) == len(lite_ids),
        },
        "lite300": summarize(lite_re, "Lite validated 300", total),
        "full2294": summarize(full_re, "test split 全量 2294", total),
    }

    # 交叉核对：S1 m 由 targets 重算 == 记录值
    bad = [lb["iid"] for lb in full_re if len(lb["targets"]["S1"]) != lb["m"]["S1"]]
    summary["consistency"]["m_equals_target_count_violations"] = bad

    (outdir / "q1_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(summary["timing_s"], indent=2))
    print("lite300 S1 dist:", json.dumps(summary["lite300"]["S1_main_distribution"]["counts"]))
    print("full2294 S1 dist:", json.dumps(summary["full2294"]["S1_main_distribution"]["counts"]))
    print("full2294 multi-file n:", summary["full2294"]["multi_file_layer"]["n_multi_file"])
    print("violations:", bad[:5], "lite_missing:", missing_lite[:5])


if __name__ == "__main__":
    main()
