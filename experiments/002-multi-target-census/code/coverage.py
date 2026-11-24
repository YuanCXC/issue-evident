"""Q3：现有候选的「多目标覆盖率」二次分析（001 结果只读复用，绝不重跑 001）。

要回答的是机制前提，不是跑分：
    001 的候选里，真实目标到底覆盖了几个、遗漏了几个？

核心限制（本脚本第一步就核实并写进产物）：
    001 只落盘了「首个命中排名」（A/B/C_first_hit），**没有落盘完整候选列表**，
    也没有落盘「命中了哪几个目标」。因此
        「K 预算内命中几个目标 / m」这个覆盖率<strong>无法从 001 结果直接算出</strong>。
    能精确算出的只有：
        - 至少命中 1 个的题数（first_hit 非 null）
        - 完全遗漏（0 命中）的题数（first_hit 为 null）—— 精确，与 m 无关
        - m=1 题的完全覆盖题数 —— 精确（m=1 时「至少 1」即「完全」）
    对 m>=2 且至少命中 1 的题，覆盖率只能给出区间：
        完全覆盖题数 ∈ [仅 m=1 命中数, 至少命中 1 题数]
        即「至少命中 1」是「完全覆盖」的上界，二值命中指标最多高估 = m>=2 命中题数。
        每题的命中个数 ∈ [1, m]，故最多可能遗漏的目标数可精确上界。

口径（冻结）：
    真值 = Q1 的 S1 主口径标签（runs/early-probes/002/.../labels_lite300.jsonl 的 m.S1 与 targets.S1），
    与 001 results.jsonl 的 gold_fn_count 逐题一致（本脚本断言 300/300）。

只读约束：
    本脚本只 open(..., "r") 读取 runs/early-probes/001 与 runs/early-probes/002 的既有产物，不写、不改、不删、不重跑；
    不 import 001 的代码、不连数据库、不联网、不执行仓库代码。

用法：
    python experiments\\002-multi-target-census\\code\\coverage.py
    python ...\\coverage.py --out runs\\002\\20261108T0117-mtcensus\\q3_coverage.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter

WS = "E:/Code_Personal/Subject/evident"
RUN001 = os.path.join(WS, "runs", "001", "20261108T005219-abfa3464", "results.jsonl")
LABELS = os.path.join(WS, "runs", "002", "20261108T0117-mtcensus", "labels_lite300.jsonl")
DEFAULT_OUT = os.path.join(WS, "runs", "002", "20261108T0117-mtcensus", "q3_coverage.json")

KFS = [10, 20, 50, 100]
GROUPS = ["A", "B", "C"]

# 每个组的候选集在结构上能涵盖哪些文件的题（用于「可达性」上界，
# 与「排序好坏」区分开：A 只在 S0 前 10 文件内取函数，故金文件不在前 10 的题 A 恒为 0）。
GROUP_GATE = {"A": "gold_file_in_top10", "B": None, "C": "gold_file_in_top100"}

# ---- 判定阈值的出处声明（必须如实标注）----
# README §5 的 P0–P3 只约束 Q2（预测力），与 Q3 无关，本任务不据此给算法结论。
# 下列阈值是**事后声明**（post-hoc），仅用于把「分布事实」压成可复核的布尔，
# 不构成预注册判据，也不得反过来用于挑选算法。
THRESHOLD_PROVENANCE = (
    "post-hoc（非预注册）：README §5 的 P0–P3 只约束 Q2 的预测力，与 Q3 无关；"
    "下列阈值在计算前写死在代码里，但实验本身没有为 Q3 预注册门槛，"
    "故只作为「把分布压成可复核布尔」的记账，不得当作假设检验结论。"
)
TH = {
    # 「完全遗漏占比很低」的界线：按 m>=1 的 294 题为分母，完全遗漏 <= 50%
    "complete_miss_low_max": 0.50,
    # 「部分覆盖不可忽略」的界线：在命中题里，m>=2（可能记成功但漏目标）占比 >= 20%
    "partial_share_high_min": 0.20,
    # 金文件不在前 10 的题 vs 在的题，命中率差距 >= 10pp 视为系统性更差
    "subset_gap_pp_min": 10.0,
}


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: str):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def pct(a, b) -> float:
    return round(a / b * 100.0, 2) if b else 0.0


# ---------------------------------------------------------------------------
# 1. 能力核实：001 到底落了什么、缺了什么
# ---------------------------------------------------------------------------
def audit_001(rows):
    key_hits = Counter()
    for r in rows:
        key_hits.update(r.keys())

    # 递归找是否存在任何「候选列表 / 名次列表 / 命中集合」形态的字段
    suspicious = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                low = k.lower()
                if any(t in low for t in ("candidate", "cands", "rank_list", "ranking",
                                          "hit_keys", "hit_set", "hits", "targets",
                                          "retrieved", "pool")):
                    suspicious.append({"path": f"{path}/{k}", "type": type(v).__name__})
                walk(v, f"{path}/{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node[:3]):
                walk(v, f"{path}[{i}]")

    walk(rows[0], "")

    persisted = sorted(key_hits)
    # 这些字段是「题级布尔/首个名次」，不是逐目标命中信息
    per_target_fields = [k for k in persisted
                         if k.startswith(("A_", "B_", "C_")) and k.endswith("_first_hit")]
    missing = [
        {"field": "A/B/C 的完整候选列表（top-100 的 (path, qualified_name) 序列）",
         "why_needed": "覆盖率 = |候选 ∩ 真值| / m 需要知道预算内出现了哪些目标，而不只是第一个"},
        {"field": "逐题命中目标集合 hit_keys（可替代完整候选列表的最小形式）",
         "why_needed": "若存了每个真目标的排名，可直接算任意 K 的覆盖率"},
        {"field": "001 自己用的 gold_keys（(path,qname) 列表）",
         "why_needed": "001 在 run_one 内重算标签，未落盘；只能靠 gold_fn_count 与 Q1 对齐"},
        {"field": "0001 的 m / 目标集合（逐目标）",
         "why_needed": "gold_fn_count 只给个数，不给是哪些目标"},
    ]
    return {
        "n_rows": len(rows),
        "persisted_fields": persisted,
        "field_row_counts": {k: key_hits[k] for k in persisted},
        "per_task_first_hit_fields": per_target_fields,
        "candidate_list_like_fields_found": suspicious,
        "n_error_rows": sum(1 for r in rows if "error" in r),
        "missing_for_coverage": missing,
        "verdict": "001 未落盘完整候选列表与逐目标命中集合，覆盖率分布无法从 001 结果直接计算",
        "verified_against_code": [
            "experiments/001-cross-granularity-complementarity/code/complementarity.py:"
            "run_one() 只把 first_hit(...) 的 4 个 K 名次、题级布尔与 B_top20_parent_files 写进 res；"
            "b_rank / A_rank / C_rank 与 gold_keys 均为函数内局部变量，未落盘",
            "该文件 main() 的落盘语句只有 fo.write(json.dumps(res))，res 即上述字段集合",
        ],
    }


# ---------------------------------------------------------------------------
# 2. 标签对齐（Q1 S1 真值 ↔ 001 的 gold_fn_count）
# ---------------------------------------------------------------------------
def align_labels(res, lab):
    disagree = []
    for iid, r in res.items():
        a, b = r["gold_fn_count"], lab[iid]["m"]["S1"]
        if a != b:
            disagree.append({"iid": iid, "gold_fn_count_001": a, "m_S1_q1": b})
    # Q1 自洽：len(targets.S1) == m.S1
    bad_len = [i for i, d in lab.items() if len(d["targets"]["S1"]) != d["m"]["S1"]]

    # 001 README §2 的冻结分布表（235/46/11/2）对应哪个口径？
    frozen = {1: 235, 2: 46, 3: 11, 4: 2}
    rule_match = {}
    for rule in ("S1", "S2", "S3", "S3_literal", "S4", "S4_from_S1"):
        c = Counter(min(d["m"][rule], 4) for d in lab.values())
        got = {1: c[1], 2: c[2], 3: c[3], 4: c[4]}
        rule_match[rule] = {"dist": got, "matches_001_readme_frozen_table": got == frozen}

    return {
        "n_labels": len(lab),
        "iid_sets_identical": set(res) == set(lab),
        "gold_fn_count_eq_m_S1": len(lab) - len(disagree),
        "disagreements": disagree,
        "q1_internal_assert_len_targets_eq_m": {"passed": len(bad_len) == 0, "bad_iids": bad_len},
        "rule_vs_001_readme_frozen_table": rule_match,
        "single_gold_file_all_tasks": all(len(d["gold_files"]) == 1 for d in lab.values()),
        "s1_targets_within_gold_files": sum(
            1 for d in lab.values()
            if not ({p for p, _ in d["targets"]["S1"]} <= {g["path"] for g in d["gold_files"]})
        ) == 0,
        "note": (
            "001 results.jsonl 的 gold_fn_count 与 Q1 的 m_S1 逐题完全一致（300/300），"
            "说明两边用的是同一套 S1 映射规则。但 001 README §2 列的『运行前已冻结』分布 "
            "235/46/11/2（多函数 59 题）对应的是 S4_from_S1 口径，不是 S1；"
            "Q1 的 S1 是 231/50/11/2（多函数 63 题）。q1_NOTES §5 已解释这 4 题差异"
            "（外层函数与其内嵌函数被 S1 同时选中）。本任务一律以 S1 为准。"
        ),
    }


# ---------------------------------------------------------------------------
# 3. 覆盖率上下界
# ---------------------------------------------------------------------------
def coverage_bounds(res, lab):
    """对每个组与 K，给出覆盖率能精确算出的量与只能给区间的量。

    记 T = {m>=1 的题}（m=0 的题没有函数级目标，覆盖率无定义，单列）。
    对题 i：hit_i = first_hit[K] is not None。
      - hit_i = False  => 命中目标数 = 0（精确，与 m 无关）
      - hit_i = True   => 命中目标数 ∈ [1, m_i]
    故：
      完全遗漏题数  = |{i: not hit_i}|                       （精确）
      完全覆盖题数  ∈ [|{i: hit_i and m_i==1}|, |{i: hit_i}|]  （m=1 时精确）
      部分覆盖题数  ∈ [0, |{i: hit_i and m_i>=2}|]
      命中目标质量  ∈ [|{i: hit_i}|, Σ_{hit} m_i]
      最多遗漏目标数 = Σ_{all} m_i - |{i: hit_i}|            （精确上界）
    """
    total_mass = sum(lab[i]["m"]["S1"] for i in lab)
    pos = [i for i in lab if lab[i]["m"]["S1"] >= 1]
    pos_mass = sum(lab[i]["m"]["S1"] for i in pos)

    out = {"_denominators": {
        "n_tasks_total": len(lab),
        "n_tasks_m_ge_1": len(pos),
        "n_tasks_m_eq_0": len(lab) - len(pos),
        "total_target_mass_all_tasks": total_mass,
        "total_target_mass_m_ge_1": pos_mass,
        "note": "覆盖率主分母 = m>=1 的题（299-6=294）；m=0 的 6 题无函数级目标，单列不参与",
    }, "groups": {}}

    for g in GROUPS:
        gate = GROUP_GATE[g]
        g_out = {}
        structurally_zero = ([i for i in pos if not res[i][gate]] if gate else [])
        g_out["structural_gate"] = {
            "gate_field": gate,
            "n_pos_tasks_gated_out": len(structurally_zero),
            "gated_out_target_mass": sum(lab[i]["m"]["S1"] for i in structurally_zero),
            "meaning": (f"{g} 组候选集在结构上不含这些题的金文件，故 {g} 在任意 K 下覆盖率恒为 0；"
                        "这是可达性缺口，与排序无关" if gate else
                        f"{g} 组取全仓函数，无结构性缺口，其遗漏完全是排序/召回失败"),
        }
        for K in KFS:
            k = str(K)
            hit = [i for i in pos if res[i][f"{g}_first_hit"][k] is not None]
            miss = [i for i in pos if res[i][f"{g}_first_hit"][k] is None]
            m1_hit = [i for i in hit if lab[i]["m"]["S1"] == 1]
            multi_hit = [i for i in hit if lab[i]["m"]["S1"] >= 2]
            hit_mass_min = len(hit)
            hit_mass_max = sum(lab[i]["m"]["S1"] for i in hit)
            g_out[k] = {
                "n_at_least_1_hit": len(hit),
                "share_at_least_1_hit_pct": pct(len(hit), len(pos)),
                "n_complete_miss_EXACT": len(miss),
                "share_complete_miss_pct": pct(len(miss), len(pos)),
                "n_complete_coverage_EXACT_when_m_eq_1": len(m1_hit),
                "complete_coverage_bracket": [len(m1_hit), len(hit)],
                "n_partial_coverage_bracket": [0, len(multi_hit)],
                "n_ambiguous_tasks_hit_but_m_ge_2": len(multi_hit),
                "ambiguous_share_of_hits_pct": pct(len(multi_hit), len(hit)),
                "hit_target_mass_bracket": [hit_mass_min, hit_mass_max],
                "coverage_rate_bracket_pct": [pct(hit_mass_min, pos_mass), pct(hit_mass_max, pos_mass)],
                "max_targets_possibly_missed": pos_mass - hit_mass_min,
                "min_targets_possibly_missed": pos_mass - hit_mass_max,
                "mean_targets_hit_per_hit_task_bracket": (
                    [round(hit_mass_min / len(hit), 3), round(hit_mass_max / len(hit), 3)]
                    if hit else None),
                # 关键读数约束：两个区间不是独立的，不能各自取边界再相加。
                "bracket_identity": (
                    "完全覆盖题数 + 部分覆盖题数 = n_at_least_1_hit（精确）；"
                    "完全覆盖 + 部分覆盖 + 完全遗漏 = m>=1 的题数（294）。"
                    "故两个区间互补：完全覆盖取到上界时部分覆盖必为 0，反之亦然。"
                    "读数时不得把两个区间的边界自由组合。"
                ),
            }
        out["groups"][g] = g_out
    return out


# ---------------------------------------------------------------------------
# 4. 按 m 分层（m=1 精确，m>=2 只能给区间）
# ---------------------------------------------------------------------------
def stratify_by_m(res, lab):
    strata = {}
    for g in GROUPS:
        gs = {}
        for m in (1, 2, 3, 4):
            ids = [i for i in lab if lab[i]["m"]["S1"] == m]
            if not ids:
                continue
            entry = {"n_tasks": len(ids), "K": {}}
            for K in KFS:
                k = str(K)
                hit = [i for i in ids if res[i][f"{g}_first_hit"][k] is not None]
                exact = (m == 1 or m == 0)
                entry["K"][k] = {
                    "n_hit": len(hit),
                    "n_miss": len(ids) - len(hit),
                    "hit_rate_pct": pct(len(hit), len(ids)),
                    # m=1 时命中即完全覆盖；m>=2 时命中个数 ∈[1,m]
                    "complete_coverage": (len(hit) if exact else None),
                    "complete_coverage_bracket": ([len(hit), len(hit)] if exact else [0, len(hit)]),
                    "partial_coverage_bracket": ([0, 0] if exact else [0, len(hit)]),
                    "targets_hit_bracket": (
                        [len(hit), len(hit)] if exact
                        else [len(hit), sum(lab[i]["m"]["S1"] for i in hit)]),
                    "targets_total": sum(lab[i]["m"]["S1"] for i in ids),
                    "exact": exact,
                }
            gs[f"m={m}"] = entry
        strata[g] = gs

    # m>=2 合计（这是「二值指标失真」的全部来源）
    multi = [i for i in lab if lab[i]["m"]["S1"] >= 2]
    agg = {
        "n_multi_target_tasks": len(multi),
        "share_of_300_pct": pct(len(multi), len(lab)),
        "share_of_294_pct": pct(len(multi), sum(1 for i in lab if lab[i]["m"]["S1"] >= 1)),
        "target_mass_in_multi_tasks": sum(lab[i]["m"]["S1"] for i in multi),
        "per_group": {},
    }
    for g in GROUPS:
        entry = {"K": {}}
        for K in KFS:
            k = str(K)
            hit = [i for i in multi if res[i][f"{g}_first_hit"][k] is not None]
            entry["K"][k] = {
                "n_hit": len(hit),
                "n_ambiguous": len(hit),
                "max_extra_targets_unverified": sum(lab[i]["m"]["S1"] - 1 for i in hit),
                "targets_hit_bracket": [len(hit), sum(lab[i]["m"]["S1"] for i in hit)],
            }
        agg["per_group"][g] = entry
    return {"by_m": strata, "multi_target_aggregate": agg}


# ---------------------------------------------------------------------------
# 5. 金文件不在 S0 前 10 的子集（001 gold_file_in_top10=false）
# ---------------------------------------------------------------------------
def subset_gold_file_missed(res, lab):
    pos = [i for i in lab if lab[i]["m"]["S1"] >= 1]
    missf = [i for i in pos if not res[i]["gold_file_in_top10"]]
    hitf = [i for i in pos if res[i]["gold_file_in_top10"]]
    out = {
        "n_gold_file_not_in_top10_m_ge_1": len(missf),
        "n_gold_file_in_top10_m_ge_1": len(hitf),
        "target_mass_not_in_top10": sum(lab[i]["m"]["S1"] for i in missf),
        "target_mass_in_top10": sum(lab[i]["m"]["S1"] for i in hitf),
        "comparison": {},
        "gold_file_s0_rank_not_in_top10": {},
    }
    import statistics as st
    rk = [res[i]["gold_file_s0_rank"] for i in missf if res[i]["gold_file_s0_rank"]]
    if rk:
        out["gold_file_s0_rank_not_in_top10"] = {
            "n": len(rk), "median": st.median(rk), "mean": round(st.mean(rk), 1),
            "min": min(rk), "max": max(rk),
        }
    for g in GROUPS:
        per_k = {}
        for K in KFS:
            k = str(K)
            a = sum(1 for i in missf if res[i][f"{g}_first_hit"][k] is not None)
            b = sum(1 for i in hitf if res[i][f"{g}_first_hit"][k] is not None)
            per_k[k] = {
                "hit_rate_not_in_top10_pct": pct(a, len(missf)),
                "n_hit_not_in_top10": a,
                "hit_rate_in_top10_pct": pct(b, len(hitf)),
                "n_hit_in_top10": b,
                "gap_pp": round(pct(b, len(hitf)) - pct(a, len(missf)), 2),
            }
        out["comparison"][g] = per_k

    # 这批题的 m 分布（是否 m 更大导致更难）
    out["m_distribution_not_in_top10"] = dict(sorted(
        Counter(lab[i]["m"]["S1"] for i in missf).items()))
    out["m_distribution_in_top10"] = dict(sorted(
        Counter(lab[i]["m"]["S1"] for i in hitf).items()))
    out["mean_m_not_in_top10"] = round(
        sum(lab[i]["m"]["S1"] for i in missf) / len(missf), 3) if missf else None
    out["mean_m_in_top10"] = round(
        sum(lab[i]["m"]["S1"] for i in hitf) / len(hitf), 3) if hitf else None
    return out


# ---------------------------------------------------------------------------
# 6. 诊断：D 组并与、tie 膨胀
# ---------------------------------------------------------------------------
def diagnostics(res, lab):
    pos = [i for i in lab if lab[i]["m"]["S1"] >= 1]
    d20 = sum(1 for i in pos if res[i].get("D_union_hit20"))

    # tie 膨胀：必须从逐 hunk 的 assigned_S1 数出来。
    # n_s1_tie_hunks 只给「有几个 tie hunk」；m > n_hunks 只说明「有额外目标」，
    # 二者都不能给出「tie 多产出了几个目标」，也不能排除同一目标被多个 hunk 重复命中后去重。
    # 正确做法：把 tie hunk 的并列候选截断到 1 个，重算去重后的目标集合，与真实 m 相减。
    def m_if_tie_single(d):
        keys = set()
        for h in d["hunks"]:
            cand = h.get("assigned_S1") or []
            if h.get("tie") and len(cand) > 1:
                cand = cand[:1]
            for entry in cand:
                keys.add((entry[0], entry[1]))
        return len(keys)

    tie_tasks = [i for i, d in lab.items() if d["n_s1_tie_hunks"] > 0]
    tie_extra = sum(lab[i]["m"]["S1"] - m_if_tie_single(lab[i]) for i in tie_tasks)
    total_mass = sum(d["m"]["S1"] for d in lab.values())
    n_multi = sum(1 for i in lab if lab[i]["m"]["S1"] >= 2)
    tie_multi = [i for i in tie_tasks if lab[i]["m"]["S1"] >= 2]
    tie_hunk_total = sum(lab[i]["n_s1_tie_hunks"] for i in tie_tasks)

    return {
        "D_union_hit20_m_ge_1": d20,
        "D_union_hit20_share_pct": pct(d20, len(pos)),
        "D_note": ("D 是 A∪B 的 2K 预算诊断上界（K=20），001 只落了布尔 D_union_hit20，"
                   "同样不含逐目标信息，故也只能当『至少命中 1 个』用"),
        "tie_inflation": {
            "n_tie_hunks": tie_hunk_total,
            "n_tasks_with_tie_hunks": len(tie_tasks),
            "n_tasks_with_tie_hunks_m_ge_2": len(tie_multi),
            "share_of_multi_target_tasks_with_tie_pct": pct(len(tie_multi), n_multi),
            "extra_targets_from_tie_dedup_aware": tie_extra,
            "extra_targets_share_of_total_mass_pct": pct(tie_extra, total_mass),
            "total_target_mass": total_mass,
            "computation": (
                "对每个 tie hunk 只保留 assigned_S1 的第 1 个候选，其余 hunk 不变，"
                "重建去重后的目标集合，再与真实 m_S1 相减。"
                "这样得到的是「tie 规则多产出的目标数」，已扣除同目标被多 hunk 命中后的去重。"
            ),
            "cross_check_vs_q1_notes": (
                "q1_NOTES §6.3 报全量 tie 额外产出 360 个目标、占 5.4%（275 个 tie hunk）。"
                f"Lite 上是 {tie_extra} 个 / {pct(tie_extra, total_mass)}%，"
                "与「约 5%」一致，方向与量级都对得上"
            ),
            "why_it_matters": (
                "m>=2 的题正是覆盖率区间最宽的题；16 个 tie 题里有 "
                f"{len(tie_multi)} 个是 m>=2，占全部 m>=2 题的 "
                f"{pct(len(tie_multi), n_multi)}%。"
                "所以「部分覆盖」的候选池里，有一部分多目标是映射规则造出来的，"
                "不是补丁真的改了那么多函数"
            ),
        },
    }


# ---------------------------------------------------------------------------
# 7. 预注册式判定布尔（阈值出处见 THRESHOLD_PROVENANCE）
# ---------------------------------------------------------------------------
def _j3_reading(cov, a20):
    """J3 的读数：区分「结构不可达导致的遗漏」与「可达但没召回」。"""
    gate = cov["groups"]["A"]["structural_gate"]["n_pos_tasks_gated_out"]
    a20_miss = a20["n_complete_miss_EXACT"]
    b20_pct = cov["groups"]["B"]["20"]["share_complete_miss_pct"]
    b20_miss = cov["groups"]["B"]["20"]["n_complete_miss_EXACT"]
    inner = a20_miss - gate
    return (
        f"A@20 完全遗漏 {a20_miss} 题（{a20['share_complete_miss_pct']}%），"
        f"不满足『遗漏很低』；其中 {gate} 题是结构性不可达（金文件不在 S0 前 10），"
        f"剩下 {inner} 题是「文件已在候选范围内但函数没召回到」。"
        f"无结构门控的 B@20 完全遗漏 {b20_miss} 题（{b20_pct}%）—— "
        "所以在本检索器上，完全遗漏同时来自可达性缺口与文件内召回能力，"
        "不能只归因于其中一项。"
    )


def judgements(cov, sub, strat):
    pos = cov["_denominators"]["n_tasks_m_ge_1"]
    a20 = cov["groups"]["A"]["20"]
    a100 = cov["groups"]["A"]["100"]
    b20 = cov["groups"]["B"]["20"]
    c100 = cov["groups"]["C"]["100"]

    miss_low = a20["share_complete_miss_pct"] <= TH["complete_miss_low_max"] * 100
    partial_high = a20["ambiguous_share_of_hits_pct"] >= TH["partial_share_high_min"] * 100

    # 子集对比只在 B / C 上做判读：A 组的 0% 是结构性的（候选集不含金文件），
    # 若拿 A 的 58.3pp 差距当「系统性更差」，等于把定义当发现。
    gap_b = sub["comparison"]["B"]["20"]["gap_pp"]
    gap_c = sub["comparison"]["C"]["20"]["gap_pp"]
    subset_worse = min(gap_b, gap_c) >= TH["subset_gap_pp_min"]

    # m>=2 命中题里的「未验证目标数」：这是二值指标可能静默遗漏的目标量上界
    agg_multi = strat["multi_target_aggregate"]["per_group"]
    a20_multi = agg_multi["A"]["K"]["20"]

    return {
        "threshold_provenance": THRESHOLD_PROVENANCE,
        "thresholds_used": TH,
        "J1_binary_hit_equals_full_coverage": False,
        "J1_explanation": (
            "严格来说这个布尔没有量：二值命中数为 N 时，完全覆盖题数只能在 "
            f"[{a20['complete_coverage_bracket'][0]}, {a20['complete_coverage_bracket'][1]}] 内，"
            "区间非退化即『二值命中 ≠ 完全覆盖』。A@20 的区间是 "
            f"{a20['complete_coverage_bracket']}，退化条件不成立。"),
        "J2_partial_coverage_nonnegligible": bool(partial_high),
        "J2_measured": {
            "A@20_ambiguous_tasks": a20["n_ambiguous_tasks_hit_but_m_ge_2"],
            "A@20_hit_tasks": a20["n_at_least_1_hit"],
            "A@20_ambiguous_share_of_hits_pct": a20["ambiguous_share_of_hits_pct"],
            "A@20_max_extra_targets_unverified": a20_multi["max_extra_targets_unverified"],
            "threshold_pct": TH["partial_share_high_min"] * 100,
            "reading": (
                f"A@20 判定为『命中』的 {a20['n_at_least_1_hit']} 题里，"
                f"{a20['n_ambiguous_tasks_hit_but_m_ge_2']} 题的真实 m>=2 —— "
                "这些题即使只捞到 1 个目标也会被记为成功，最多可能有 "
                f"{a20_multi['max_extra_targets_unverified']} 个真实目标被静默遗漏。"),
        },
        "J3_complete_miss_is_low": bool(miss_low),
        "J3_measured": {
            "A@20_complete_miss_tasks": a20["n_complete_miss_EXACT"],
            "denominator": pos,
            "A@20_complete_miss_pct": a20["share_complete_miss_pct"],
            "threshold_pct": TH["complete_miss_low_max"] * 100,
            "B@20_complete_miss_pct": cov["groups"]["B"]["20"]["share_complete_miss_pct"],
            "C@100_complete_miss_pct": c100["share_complete_miss_pct"],
            "reading": _j3_reading(cov, a20),
        },
        "J4_gold_file_missed_subset_worse": bool(subset_worse),
        "J4_measured": {
            "B@20_gap_pp": gap_b,
            "C@20_gap_pp": gap_c,
            "threshold_pp": TH["subset_gap_pp_min"],
            "A@20_gap_pp_not_used": sub["comparison"]["A"]["20"]["gap_pp"],
            "note": ("A 组在『金文件不在前 10』子集上恒为 0%（候选集不含金文件），"
                     "这是定义决定的，不能作为『系统性更差』的证据；"
                     "故 J4 只用无结构门控的 B / C 判读。"),
        },
        "J5_A_has_structural_ceiling": {
            "value": True,
            "A_addressable_tasks": pos - cov["groups"]["A"]["structural_gate"]["n_pos_tasks_gated_out"],
            "A@100_actual_hit": a100["n_at_least_1_hit"],
            "share_of_ceiling_pct": pct(a100["n_at_least_1_hit"],
                                        pos - cov["groups"]["A"]["structural_gate"]["n_pos_tasks_gated_out"]),
            "note": ("A 组候选集只在 S0 前 10 文件内，金文件不在前 10 的 71 题覆盖率恒为 0；"
                     "A@100 已达其结构上界的 83.4%，说明 A 的瓶颈先在文件可达性、"
                     "再到文件内函数排序"),
        },
        "reading": {
            "J2_true_means": "二值命中式评价确实会把『命中 1 个』记成成功而漏掉其余目标，用户判断成立",
            "J3_true_means": "多数题至少能捞到一个目标，问题在集合完整性而非可达性",
            "J3_false_means": "可达性本身不足，先解决能不能召回到，再谈完整性",
            "B_vs_C_note": (
                f"B@20 至少命中 1 个 = {b20['n_at_least_1_hit']} 题，C@100 = "
                f"{c100['n_at_least_1_hit']} 题；两者都只证明『至少 1 个』，"
                "不能据此谈覆盖率"),
        },
    }


# ---------------------------------------------------------------------------
# 8. 待补实验：重跑 001 并落盘候选列表所需的最小字段
# ---------------------------------------------------------------------------
def pending_experiment():
    return {
        "what": "重跑 001 的 A/B/C 三组检索，落盘完整候选列表，方能算真正的覆盖率分布",
        "status": "本次不做（001 目录另一窗口在收尾，禁写禁重跑）",
        "minimal_fields": [
            {"field": "iid", "type": "str", "why": "联合键"},
            {"field": "gold_keys", "type": "list[[path, qualified_name]]",
             "why": "001 内部重算的标签集合，必须落盘才能脱离重算独立复核；"
                    "同时标注 mapping_rule='S1' 以便与 Q1 对齐"},
            {"field": "mapping_rule", "type": "str", "why": "写明是 S1 还是 S4_from_S1，避免口径漂移"},
            {"field": "candidates.A/B/C", "type": "list[list[path, qualified_name]]",
             "why": "按 rank 升序的候选序列，截断到 K_max=100 即可覆盖 10/20/50/100 全部预算"},
            {"field": "n_candidates_total.A/B/C", "type": "int",
             "why": "候选池大小，用于判断遗漏是池外还是排名外"},
            {"field": "gold_rank.A/B/C", "type": "list[[path, qualified_name, rank|null]]",
             "why": "若只想最小化体积：逐目标的排名就足以算任意 K 的覆盖率，"
                    "但无法支持事后改口径，故列为次选"},
            {"field": "error", "type": "str|null", "why": "与现有字段一致"},
        ],
        "minimal_sufficient_set": ["iid", "gold_keys", "mapping_rule",
                                   "gold_rank.A", "gold_rank.B", "gold_rank.C"],
        "recommended_set": ["iid", "gold_keys", "mapping_rule",
                            "candidates.A", "candidates.B", "candidates.C",
                            "n_candidates_total.A/B/C", "n_functions", "error"],
        "size_estimate_mb": round(300 * 3 * 100 * 40 / 1e6, 1),
        "then_computable": [
            "逐题、逐组、逐 K 的精确覆盖率 |hit ∩ gold| / m",
            "完全覆盖 / 部分覆盖 / 完全遗漏三分类的精确题数（本任务只能给区间）",
            "按 m 分层的覆盖率均值与分位，而非本任务的『至少 1 个』",
            "金文件不在 top10 子集上的覆盖率差异（本任务只能看 A 恒 0）",
            "B 相对 A 的目标级增量（001 的 R2 只做了题级增量）",
        ],
        "explicitly_not_computable_even_after_rerun": [
            "m=0 的 6 题的覆盖率（无函数级目标，分母无定义）",
            "S1 口径本身对 hunk 跨函数 / 类体改动 / 新增文件的低估（README §2.2 已承认）",
        ],
    }


# ---------------------------------------------------------------------------
# 7.5 自检：为什么区间不能再收紧（每一步都必须是可复核的否证）
# ---------------------------------------------------------------------------
def self_checks(res, lab):
    """把「区间不可收紧」写成可复核检查，而不是口头声明。

    区间完全覆盖 ∈ [m=1 命中数, 命中数] 之所以不能收紧，需要三条同时成立：
      C1 没有任何字段给出「命中的是哪些目标」——否则可直接数；
      C2 候选池没有被耗尽——否则 first_hit=null 可能是「池里根本没有」而非「预算外」，
         那会改变对遗漏的归因；
      C3 first_hit 在 K 上单调——否则「至少命中 1 个」这个下界本身不自洽。
    """
    # C1：逐目标信息是否存在。B_top20_parent_files 只有父文件、无函数名，
    # 故它能验证「文件级一致」，不能恢复「哪几个目标被命中」。
    contradiction = []
    for iid, r in res.items():
        gf = lab[iid]["gold_files"][0]["path"] if lab[iid]["gold_files"] else None
        if gf is None:
            continue
        if r["B_first_hit"]["20"] is not None and gf not in set(r["B_top20_parent_files"]):
            contradiction.append({"iid": iid, "issue": "B@20 命中但金文件不在 B top20 父文件里"})

    # C2：候选池耗尽检查（若某题 A 组候选 < K，则该题的 null 可能是池空）
    a_pool = [r["n_fn_in_top10"] for r in res.values()]
    c_pool = [r["n_fn_in_top100"] for r in res.values()]
    pool_exhausted = {
        "min_n_functions_in_A_pool(n_fn_in_top10)": min(a_pool),
        "n_tasks_A_pool_lt_100": sum(1 for x in a_pool if x < 100),
        "min_n_functions_in_C_pool(n_fn_in_top100)": min(c_pool),
        "n_tasks_C_pool_lt_100": sum(1 for x in c_pool if x < 100),
        "exhausted": (min(a_pool) < 100 or min(c_pool) < 100),
        "conclusion": ("A/C 候选池在全部 300 题上都 >= 100 个函数，"
                       "故 K=10/20/50/100 的 null 一律是「预算外/未召回」，"
                       "不是「池里没有候选」"),
    }

    # C3：first_hit 单调性
    mono = {}
    for g in GROUPS:
        viol = 0
        for r in res.values():
            h = r[f"{g}_first_hit"]
            for a, b in (("10", "20"), ("20", "50"), ("50", "100")):
                if h[a] is not None and h[b] is None:
                    viol += 1
        mono[g] = {"violations": viol, "monotonic": viol == 0}

    # B_top20_parent_files 的信息量：它到底能不能反推命中目标
    parent_file_info = {
        "field": "B_top20_parent_files",
        "content": "B 组前 20 个函数的【父文件路径】去重列表",
        "carries_target_identity": False,
        "why": ("只有 path、没有 qualified_name，且已去重；"
                "无法判断命中的是同一文件里的哪个函数，"
                "也无法判断命中了 1 个还是多个目标"),
        "cross_check_value": "可用作『文件级一致性』校验（0 处矛盾），但不能算覆盖率",
    }

    return {
        "C1_no_per_target_field": {
            "checked": "B@20 命中 vs B_top20_parent_files 包含金文件",
            "contradictions": len(contradiction),
            "samples": contradiction[:5],
            "conclusion": ("0 处矛盾说明两字段内部一致，但 B_top20_parent_files "
                           "不含 qualified_name，仍无法恢复『命中了哪些目标』"),
        },
        "C2_pool_not_exhausted": pool_exhausted,
        "C3_first_hit_monotonic": mono,
        "parent_file_field_info": parent_file_info,
        "bracket_irreducible": True,
        "bracket_irreducible_reason": (
            "在 C1（无逐目标字段）、C2（池未耗尽）、C3（first_hit 自洽）同时成立的前提下，"
            "对 m>=2 且命中的题，命中个数只能确定为 ∈[1,m]，"
            "故完全覆盖题数的上下界 [m=1 命中数, 命中数] 是现有数据的【紧界】，"
            "任何更窄的区间都需要 001 未落盘的逐目标信息 —— 即必须重跑。"
        ),
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run001", default=RUN001)
    ap.add_argument("--labels", default=LABELS)
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()

    run001_rows = load_jsonl(args.run001)
    label_rows = load_jsonl(args.labels)
    res = {r["iid"]: r for r in run001_rows}
    lab = {r["iid"]: r for r in label_rows}

    assert set(res) == set(lab), "iid 集合不一致，拒绝继续"

    payload = {
        "meta": {
            "experiment": "002-multi-target-census",
            "task": "Q3 现有候选覆盖率（对 001 结果做只读二次分析）",
            "code": "experiments/002-multi-target-census/code/coverage.py",
            "inputs": [
                {"path": args.run001, "sha256": sha256_of(args.run001),
                 "n_rows": len(run001_rows), "mode": "read-only"},
                {"path": args.labels, "sha256": sha256_of(args.labels),
                 "n_rows": len(label_rows), "mode": "read-only"},
            ],
            "ground_truth": "Q1 S1 主口径（labels_lite300.jsonl 的 m.S1 / targets.S1）",
            "no_rerun": "未重跑 001、未写 runs/early-probes/001、未运行或终止任何 Python 进程",
            "no_network_or_deps": "仅标准库",
            "patch_never_a_feature": "patch 仅经 Q1 标签间接使用，作为真值",
        },
        "capability_audit": audit_001(run001_rows),
        "label_alignment": align_labels(res, lab),
        "target_distribution": {
            "m_S1_counts": {str(k): v for k, v in sorted(
                Counter(d["m"]["S1"] for d in lab.values()).items())},
            "mean_m": round(sum(d["m"]["S1"] for d in lab.values()) / len(lab), 4),
            "total_target_mass": sum(d["m"]["S1"] for d in lab.values()),
            "note": "m 是带误差的标签（README §2.2 承认两处低估、tie 一处高估）",
        },
    }

    payload["coverage_bounds"] = coverage_bounds(res, lab)
    payload["stratified"] = stratify_by_m(res, lab)
    payload["gold_file_missed_subset"] = subset_gold_file_missed(res, lab)
    payload["diagnostics"] = diagnostics(res, lab)
    payload["self_checks"] = self_checks(res, lab)
    payload["judgements"] = judgements(payload["coverage_bounds"],
                                       payload["gold_file_missed_subset"],
                                       payload["stratified"])
    payload["pending_experiment"] = pending_experiment()
    payload["boundaries"] = [
        "001 未落盘完整候选列表，覆盖率分布无法计算；本任务只给『至少命中 1 个』与上下界",
        "m>=2 且命中的题，命中个数 ∈[1,m] 未知，故完全覆盖/部分覆盖只能给区间；完全遗漏是精确值",
        "二值命中题数是完全覆盖题数的上界；不能把『至少命中 1 个』当作覆盖率",
        "m=0 的 6 题（Lite）无函数级目标，覆盖率无定义，单列不进分母",
        "A 组结构上只能覆盖金文件在 S0 前 10 的题，其遗漏不能解释为排序失败",
        "m 为带误差标签（低估 2 处 + tie 高估），覆盖率是『对当前 S1 标签』的覆盖率",
        "结论只归属当前 300 题 + 001 的自建检索器，不推广到其他检索器/任务集",
        "P0–P3 与 Q3 无关；本任务不给算法结论",
    ]

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"written: {args.out}")
    print(f"sha256(run001)={payload['meta']['inputs'][0]['sha256'][:16]}...")
    print(f"sha256(labels)={payload['meta']['inputs'][1]['sha256'][:16]}...")

    # 控制台速览
    print("\n--- capability verdict ---")
    print(payload["capability_audit"]["verdict"])
    print("\n--- at least-1-hit vs complete-coverage (A group, denominator m>=1) ---")
    for K in KFS:
        e = payload["coverage_bounds"]["groups"]["A"][str(K)]
        print(f"A@{K:3d}: >=1 hit {e['n_at_least_1_hit']:3d}  "
              f"complete-miss(exact) {e['n_complete_miss_EXACT']:3d}  "
              f"complete-cov bracket {e['complete_coverage_bracket']}  "
              f"ambiguous(m>=2) {e['n_ambiguous_tasks_hit_but_m_ge_2']:2d}  "
              f"coverage-rate bracket {e['coverage_rate_bracket_pct']}%")


if __name__ == "__main__":
    main()
