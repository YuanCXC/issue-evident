#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Q2 可预测性判定：P0 / P1 / P2 / P3（预注册 §5 字面执行）。

判据、门槛、随机种子、模型超参全部来自
experiments/002-multi-target-census/README.md §5，冻结，本脚本内**不得**调整。

输入（只读）：
  runs/early-probes/002/20261108T0117-mtcensus/labels_lite300.jsonl   m["S1"] 为主标签
  runs/early-probes/002/20261108T0117-mtcensus/labels_full2294.jsonl  仅用于 n_gold_files × m 诊断
  runs/early-probes/002/20261108T0117-mtcensus/features_text.jsonl    T/R/F/M 四族
  runs/early-probes/002/20261108T0117-mtcensus/features_source.jsonl  C/H 两族（+ M 快照比对分支）

产物：
  runs/early-probes/002/20261108T0117-mtcensus/q2_predict.json

跑前写死、跑后不改的实现常量（§5 未写死之处，见 q2_NOTES.md 的声明段）：
  REP_SIGNALS        每族代表量：1 主 + 至多 1 次（选择规则见 notes，非按结果挑）
  CV / SEED          StratifiedKFold(5, shuffle=True, random_state=20261108)，分层键 min(m,5)
  CLS_MAX            类别合并 max：class = min(m, 4)
  P3_BINS            「按 issue 字符数分箱取中位数」的分箱数 = 5（按训练折分位数切）
  P3_ROUND           分箱中位数取整方式 = round-half-up
  EXCLUDE_COLLINEAR  h_fn_hit_ratio 与 c_hit_units/n_fn_units_total 完全同值，二者只留一个
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.stats import rankdata
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(r"E:\Code_Personal\Subject\evident")
DEFAULT_RUN = ROOT / "runs" / "002" / "20261108T0117-mtcensus"

# ------------------------------------------------------------------ 冻结判据
SEED = 20261108
N_PERM = 10000
P1_RHO_MIN = 0.30          # |rho| >= 0.30
P1_ALPHA = 0.01            # 置换检验 p < 0.01，双侧
P0_MIN_TASKS = 30          # Lite 300 中 m>=2 的题数 >= 30
P2_N_SPLITS = 5
P2_C = 1.0
P2_MAX_ITER = 2000
P2_TREE_DEPTH = 3
P3_MIN_DELTA = 0.05        # 精确率提升 >= 5pp

# ------------------------------------------------- 跑前写死（§5 未写死的部分）
CLS_MAX = 4                # 类别合并：min(m, 4)
STRAT_MAX = 5              # 分层键：min(m, 5)
P3_BINS = 5                # 长度分箱数（按训练折分位数）
P3_ROUND = "round_half_up"

# 每族代表量。**选择规则先于 P1/P2/P3 结果确定**（规则原文见 q2_NOTES.md §2）：
#   主 = §4 族标题直指的那个量；
#   次 = 该族中满足「非零率 >= 10%」「与主 |Spearman| < 0.80（不是同一个量）」
#        「不存在文档已点明的恒等重复」三个条件的字段里，按 features 文档列举顺序取第一个。
# 这条规则只用特征自身的分布与互相关，不看与 m 的相关性，故不构成「看完结果再挑」。
REP_SIGNALS: dict[str, list[str]] = {
    # T 主=字符数；t_n_nonempty_lines 与主 rho=0.861（>=0.80，同一个量）故排除，
    #   t_n_code_blocks 非零 51.7% 且与主 rho=0.317 → 次代表
    "T_text_len": ["t_n_chars", "t_n_code_blocks"],
    # R 主=要求句数；r_n_modal_hits 与主 rho=0.991 排除；r_n_bullets 非零 11.0%、rho=0.086 → 次
    #   （r_n_numbered 非零 0.7%、r_n_step_items 非零 2.0%，均 <10% 排除）
    "R_req_count": ["r_n_req_sentences", "r_n_bullets"],
    # F 主=现象计数（取覆盖面最广的 error_colon；f_n_exception 非零仅 1.9%，<10% 排除）
    "F_phenom_count": ["f_n_error_colon", "f_n_traceback"],
    # M 主=issue 提及的 .py 路径数（§4 原文首项）；m_n_py_path_mentions rho=0.993 排除
    "M_module_clue": ["m_n_py_paths", "m_n_dotted_uniq"],
    # C 主=c_hit_units；c_hit_file_spread rho=0.930 排除 → c_hit_max_file_share（集中度，rho=-0.581）
    "C_cand_competition": ["c_hit_units", "c_hit_max_file_share"],
    # H 主=h_idf_entropy；h_n_terms_df_pos rho=1.000（同一个排序）、h_fn_hit_ratio 为 C 族重复量，
    #   均排除 → h_idf_entropy_norm（rho=0.420，非零率 100%）
    "H_query_focus": ["h_idf_entropy", "h_idf_entropy_norm"],
}
TEXT_FAMILIES = ["T_text_len", "R_req_count", "F_phenom_count", "M_module_clue"]

# 共线：h_fn_hit_ratio == c_hit_units / n_fn_units_total（300/300，|diff|<1e-12）
COLLINEAR_EXCLUDED = [
    {
        "kept": "c_hit_units",
        "dropped": "h_fn_hit_ratio",
        "reason": "与 c_hit_units/n_fn_units_total 在 300/300 题上完全同值（|diff|<1e-12），同一量算了两遍；P1 表与 P2 特征集均只保留 c_hit_units",
    },
    {
        "kept": "m_n_py_paths",
        "dropped": "m_n_py_path_mentions",
        "reason": "提及次数被日志型正文放大（pylint-dev__pylint-7080 = 200），不作强度信号（q2_features_NOTES §5.4）",
    },
]


# ------------------------------------------------------------------ 读取
def _load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_inputs(run_dir: Path):
    labels = {r["iid"]: r for r in _load_jsonl(run_dir / "labels_lite300.jsonl")}
    ftext = {r["iid"]: r for r in _load_jsonl(run_dir / "features_text.jsonl")}
    fsrc = {r["iid"]: r for r in _load_jsonl(run_dir / "features_source.jsonl")}
    return labels, ftext, fsrc


def build_matrix(iids, labels, ftext, fsrc, fields):
    """按 iids 顺序组装特征矩阵；缺字段直接报错（不静默填 0）。"""
    mat = np.zeros((len(iids), len(fields)), dtype=float)
    for j, name in enumerate(fields):
        for k, iid in enumerate(iids):
            if name in ftext[iid]:
                mat[k, j] = float(ftext[iid][name])
            elif name in fsrc[iid]:
                mat[k, j] = float(fsrc[iid][name])
            else:
                raise KeyError(f"signal {name} not found for iid {iid}")
    return mat


# ------------------------------------------------------------------ P0
def check_p0(labels) -> dict:
    m_all = np.array([labels[i]["m"]["S1"] for i in labels], dtype=int)
    n_ge2 = int((m_all >= 2).sum())
    return {
        "criterion": "P0 数据量：Lite 300 中 S1 口径 m>=2 的题数 >= 30",
        "pass": bool(n_ge2 >= P0_MIN_TASKS),
        "threshold": {"min_tasks": P0_MIN_TASKS},
        "observed": {
            "n_tasks_lite300": int(len(m_all)),
            "n_tasks_m_ge_2": n_ge2,
            "n_tasks_m_eq_0": int((m_all == 0).sum()),
            "n_tasks_m_eq_1": int((m_all == 1).sum()),
            "n_tasks_m_eq_2": int((m_all == 2).sum()),
            "n_tasks_m_eq_3": int((m_all == 3).sum()),
            "n_tasks_m_ge_4": int((m_all >= 4).sum()),
            "m_dist_S1": {str(k): int(v) for k, v in zip(*np.unique(m_all, return_counts=True))},
            "mean_m": round(float(m_all.mean()), 4),
            "median_m": float(np.median(m_all)),
            "max_m": int(m_all.max()),
        },
    }


# ------------------------------------------------------------------ P1
def spearman_with_perm(x: np.ndarray, y: np.ndarray, rng: np.random.Generator) -> dict:
    """Spearman rho + 双侧置换 p（seed 固定由传入 rng 负责）。无 scipy 依赖的 p 值路径。"""
    rx = rankdata(x)
    ry = rankdata(y)
    n = len(rx)

    def _corr(a, b):
        a = a - a.mean()
        b = b - b.mean()
        den = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
        return 0.0 if den == 0.0 else float((a * b).sum()) / den

    rho = _corr(rx, ry)
    perms = np.empty(N_PERM, dtype=float)
    ry_c = ry.copy()
    for t in range(N_PERM):
        rng.shuffle(ry_c)
        perms[t] = _corr(rx, ry_c)
    # 双侧：|rho_perm| >= |rho_obs|
    n_extreme = int((np.abs(perms) >= abs(rho) - 1e-12).sum())
    p_two = (1.0 + n_extreme) / (N_PERM + 1.0)
    return {
        "spearman_rho": round(float(rho), 6),
        "p_perm_two_sided": float(p_two),
        "n_perm": N_PERM,
        "n_extreme": n_extreme,
        "n": int(n),
    }


def check_p1(iids, y, ftext, fsrc) -> dict:
    families = {}
    per_signal = {}
    for fam, fields in REP_SIGNALS.items():
        fam_rows = []
        for name in fields:
            x = build_matrix(iids, None, ftext, fsrc, [name])[:, 0]
            # 每个信号独立复现同一 seed 的置换序列（可复现，与信号顺序无关）
            rng = np.random.default_rng(SEED)
            res = spearman_with_perm(x, y, rng)
            res["signal"] = name
            res["family"] = fam
            res["is_constant"] = bool(x.std() == 0.0)
            res["nonzero_rate"] = round(float((x != 0).mean()), 4)
            res["pass"] = bool(abs(res["spearman_rho"]) >= P1_RHO_MIN and res["p_perm_two_sided"] < P1_ALPHA)
            fam_rows.append(res)
            per_signal[name] = res
        family_pass = any(r["pass"] for r in fam_rows)
        families[fam] = {
            "criterion": f"P1 单调关联：{fam} 族代表量与 m 的 |Spearman rho| >= 0.30 且置换 p < 0.01",
            "pass": bool(family_pass),
            "representatives": fam_rows,
            "best_abs_rho": round(max(abs(r["spearman_rho"]) for r in fam_rows), 6),
        }
    passed_families = [f for f, v in families.items() if v["pass"]]
    return {
        "criterion": "P1 单调关联：任一信号族代表量 |Spearman rho| >= 0.30 且置换检验 p < 0.01（seed=20261108, n_perm=10000, 双侧）",
        "pass": bool(len(passed_families) > 0),
        "threshold": {"abs_spearman_min": P1_RHO_MIN, "perm_p_max_exclusive": P1_ALPHA, "n_perm": N_PERM, "seed": SEED, "sided": "two"},
        "observed": {
            "n_eval": int(len(iids)),
            "families": families,
            "families_passed": passed_families,
            "signals_passed": [s for s, v in per_signal.items() if v["pass"]],
            "max_abs_rho_overall": round(max(abs(v["spearman_rho"]) for v in per_signal.values()), 6),
        },
        "collinearity_handling": COLLINEAR_EXCLUDED,
    }


def screen_all_fields(iids, y, ftext, fsrc) -> dict:
    """审计用：把 §4 六族里**全部**可用字段都过一遍 P1 判据（不作门槛，只落盘备查）。

    目的：证明代表量的入选与其 P1 结果无关（选择规则见 §2 与 REP_SIGNALS 注释）。
    """
    fields = [
        "t_n_chars", "t_n_nonempty_lines", "t_n_code_blocks", "t_n_paragraphs",
        "r_n_req_sentences", "r_n_modal_hits", "r_n_bullets", "r_n_numbered",
        "r_n_step_items", "r_step_sections",
        "f_n_traceback", "f_n_error_colon", "f_n_exception", "f_n_code_fences",
        "m_n_py_paths", "m_n_py_path_mentions", "m_n_dotted_uniq", "m_n_dotted_total",
        "c_hit_units", "c_hit_max_file_share", "c_hit_file_spread",
        "h_idf_entropy", "h_idf_entropy_norm", "h_n_terms_df_pos", "h_fn_hit_ratio",
        "m_n_py_paths_in_snapshot",
    ]
    out = {}
    for name in fields:
        x = build_matrix(iids, None, ftext, fsrc, [name])[:, 0]
        rng = np.random.default_rng(SEED)
        r = spearman_with_perm(x, y, rng)
        r["nonzero_rate"] = round(float((x != 0).mean()), 4)
        r["std"] = round(float(x.std()), 6)
        r["pass"] = bool(abs(r["spearman_rho"]) >= P1_RHO_MIN and r["p_perm_two_sided"] < P1_ALPHA)
        r["is_representative"] = any(name in v for v in REP_SIGNALS.values())
        out[name] = r
    return {"note": "审计用全字段 P1 结果，不作门槛；is_representative 标出实际入表代表量",
            "n_perm": N_PERM, "seed": SEED, "sided": "two",
            "results": out}


# ------------------------------------------------------------------ 建模工具
def make_lr():
    return Pipeline([
        ("scaler", StandardScaler()),
        ("clf", OneVsRestClassifier(LogisticRegression(max_iter=P2_MAX_ITER, C=P2_C, random_state=SEED), n_jobs=1)),
    ])


def make_dt():
    return Pipeline([
        ("scaler", StandardScaler()),
        ("clf", DecisionTreeClassifier(max_depth=P2_TREE_DEPTH, random_state=SEED)),
    ])


def _round_half_up(x: np.ndarray) -> np.ndarray:
    """§5 写的「四舍五入」按字面执行：half-up，不用 numpy 默认的 banker's rounding。"""
    return np.floor(np.asarray(x, dtype=float) + 0.5)


def lr_expectation_predict(pipe, X_test):
    """OvR 概率 -> 期望 -> 四舍五入 -> 截到 [1, CLS_MAX]（§5 冻结的有序化写法）。"""
    proba = pipe.predict_proba(X_test)
    cl = np.asarray(pipe.classes_, dtype=float)
    expected = proba @ cl
    pred = _round_half_up(expected)
    pred = np.clip(pred, 1, CLS_MAX).astype(int)
    return pred


def oof_eval(modes, X, y_cls, strata, x_len):
    skf = StratifiedKFold(n_splits=P2_N_SPLITS, shuffle=True, random_state=SEED)
    preds = {k: np.zeros(len(y_cls), dtype=int) for k in modes}
    fold_report = []
    for fold_i, (tr, te) in enumerate(skf.split(X, strata), start=1):
        y_tr, y_te = y_cls[tr], y_cls[te]
        row = {"fold": fold_i, "n_train": int(len(tr)), "n_test": int(len(te)),
               "train_class_counts": {str(k): int(v) for k, v in zip(*np.unique(y_tr, return_counts=True))},
               "test_class_counts": {str(k): int(v) for k, v in zip(*np.unique(y_te, return_counts=True))}}
        if "lr" in modes:
            pipe = make_lr().fit(X[tr], y_tr)
            preds["lr"][te] = lr_expectation_predict(pipe, X[te])
        if "dt" in modes:
            pipe = make_dt().fit(X[tr], y_tr)
            preds["dt"][te] = np.clip(pipe.predict(X[te]).astype(int), 1, CLS_MAX)
        if "zero_one" in modes:
            preds["zero_one"][te] = 1
        if "zero_median" in modes:
            med = int(_round_half_up(np.median(y_tr)))
            preds["zero_median"][te] = med
            row["train_median_pred"] = med
        if "heuristic_len" in modes:
            # 「按 issue 字符数分箱取中位数」：分位边界只用训练折，箱内中位数也只用训练折
            edges = np.quantile(x_len[tr], [i / P3_BINS for i in range(1, P3_BINS)])
            bin_tr = np.digitize(x_len[tr], edges)
            bin_te = np.digitize(x_len[te], edges)
            global_med = int(_round_half_up(np.median(y_tr)))
            pred = np.full(len(te), global_med, dtype=int)
            for b in np.unique(bin_te):
                sel_tr = bin_tr == b
                if sel_tr.sum() > 0:
                    pred[bin_te == b] = int(_round_half_up(np.median(y_tr[sel_tr])))
            preds["heuristic_len"][te] = pred
        fold_report.append(row)
    precision = {k: round(float((v == y_cls).mean()), 6) for k, v in preds.items()}
    return preds, precision, fold_report


def confusion(pred, true, k_max=CLS_MAX) -> dict:
    mat = {}
    for t in range(1, k_max + 1):
        mat[str(t)] = {str(p): int(((true == t) & (pred == p)).sum()) for p in range(1, k_max + 1)}
    return {"rows_true_cols_pred": mat}


def err_profile(pred, true) -> dict:
    d = pred - true
    n = len(true)
    return {
        "n": int(n),
        "exact_rate": round(float((d == 0).mean()), 6),
        "under_pred_rate": round(float((d < 0).mean()), 6),
        "over_pred_rate": round(float((d > 0).mean()), 6),
        "mean_signed_error": round(float(d.mean()), 6),
        "abs_error_mean": round(float(np.abs(d).mean()), 6),
        "delta_dist": {str(k): int(v) for k, v in zip(*np.unique(d, return_counts=True))},
    }


# ------------------------------------------------------------------ 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default=str(DEFAULT_RUN))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    run_dir = Path(args.run_dir)
    out_path = Path(args.out) if args.out else run_dir / "q2_predict.json"

    labels, ftext, fsrc = load_inputs(run_dir)

    # ---------------- P0（全 300 题，含 m=0）
    p0 = check_p0(labels)

    # ---------------- 评价集：有可测符号目标的题（m>=1），§5「评价分母」
    iids = sorted([i for i in labels if labels[i]["m"]["S1"] >= 1])
    m_raw = np.array([labels[i]["m"]["S1"] for i in iids], dtype=int)
    y_cls = np.minimum(m_raw, CLS_MAX)
    strata = np.minimum(m_raw, STRAT_MAX)

    # ---------------- P1
    p1 = check_p1(iids, m_raw, ftext, fsrc)

    # ---------------- P2 特征集：§5 写「用 P1 通过信号」
    passed_fields = []
    for fam, rows in p1["observed"]["families"].items():
        for r in rows["representatives"]:
            if r["pass"]:
                passed_fields.append(r["signal"])
    if passed_fields:
        p2_fields = passed_fields
        p2_field_source = "P1 通过信号（§5 字面）"
    else:
        p2_fields = [f for fam in REP_SIGNALS.values() for f in fam]
        p2_field_source = ("P1 全部信号族未通过（§6 规定 Q2 在 P1 处停止）；"
                           "为使 P2/P3 的预注册数字仍可复核，改用 §4 六族全部代表量作特征集运行，"
                           "其 pass/fail 仅作记录、不作机制结论")
    X = build_matrix(iids, labels, ftext, fsrc, p2_fields)
    x_len = build_matrix(iids, labels, ftext, fsrc, ["t_n_chars"])[:, 0]  # P3 启发式分箱用

    preds, precision, fold_report = oof_eval(
        ["lr", "dt", "zero_one", "zero_median", "heuristic_len"], X, y_cls, strata, x_len)

    zero_best = max(precision["zero_one"], precision["zero_median"])
    best_model = "lr" if precision["lr"] >= precision["dt"] else "dt"
    strict_all = all(
        precision[m] > precision["zero_one"] and precision[m] > precision["zero_median"]
        for m in ("lr", "dt"))
    p2 = {
        "criterion": ("P2 预测力：用 P1 通过信号做有序化 LogisticRegression 与 DecisionTree，"
                      "5 折分层 CV 下精确率须同时优于两个零模型（恒预测 m=1、恒预测训练集中位数）"),
        # 主判定取保守读法：两个冻结模型都要分别优于两个零模型。
        # 宽松读法（最优模型优于两个零模型）另行记录，两者均写入 notes。
        "pass": bool(strict_all),
        "pass_reading": "conservative: 两个冻结模型均须分别严格优于两个零模型（literal reading of『必须同时优于两个零模型』）",
        "pass_lenient_best_model": bool(precision[best_model] > zero_best),
        "threshold": {"cv": "StratifiedKFold", "n_splits": P2_N_SPLITS, "shuffle": True,
                      "random_state": SEED, "strat_key": "min(m,5)", "class_merge": "min(m,4)",
                      "logreg": {"max_iter": P2_MAX_ITER, "C": P2_C, "multiclass": "one-vs-rest -> 期望 -> 四舍五入"},
                      "tree": {"max_depth": P2_TREE_DEPTH, "random_state": SEED},
                      "must_beat_both_zero_models": True},
        "observed": {
            "n_eval": int(len(y_cls)),
            "eval_set": "Lite 300 中 m>=1（有可测符号目标）的题，m=0 的 6 题按 §5『评价分母』排除",
            "features": p2_fields,
            "feature_source": p2_field_source,
            "precision": {k: precision[k] for k in ("lr", "dt", "zero_one", "zero_median")},
            "best_model": best_model,
            "best_model_precision": precision[best_model],
            "zero_model_ref": zero_best,
            "margin_vs_zero": round(precision[best_model] - zero_best, 6),
            "per_model_beats_both_zero": {
                "lr": bool(precision["lr"] > precision["zero_one"] and precision["lr"] > precision["zero_median"]),
                "dt": bool(precision["dt"] > precision["zero_one"] and precision["dt"] > precision["zero_median"]),
            },
            "class_dist_eval": {str(k): int(v) for k, v in zip(*np.unique(y_cls, return_counts=True))},
            "fold_report": fold_report,
            "confusion": {k: confusion(preds[k], y_cls) for k in ("lr", "dt")},
            "error_profile": {k: err_profile(preds[k], y_cls) for k in ("lr", "dt")},
        },
    }

    # ---------------- P3：与「按 issue 字符数分箱取中位数」启发式比较
    heur = precision["heuristic_len"]
    best_prec = precision[best_model]
    delta = best_prec - heur
    p3 = {
        "criterion": "P3 分级收益：最优 P2 模型精确率相对「按 issue 字符数分箱取中位数」启发式的提升 >= 5pp",
        "pass": bool(delta >= P3_MIN_DELTA),
        "threshold": {"min_delta": P3_MIN_DELTA},
        "observed": {
            "heuristic": {
                "definition": "t_n_chars 按训练折 5 等分位数分箱，箱内预测 m 的中位数（round-half-up），折外评估",
                "nbins": P3_BINS, "round": P3_ROUND,
                "precision": heur,
                "beats_zero_models": bool(heur > zero_best),
            },
            "best_model": best_model,
            "best_model_precision": best_prec,
            "delta_over_heuristic": round(delta, 6),
            "delta_pp": round(delta * 100.0, 4),
        },
    }

    # ---------------- 补充诊断（不作门槛）
    diag = {}

    # 1) P2 特征只含文本族（T/R/F/M），区分「预测力来自文本」还是「来自快照规模（仓库身份）」
    text_fields = [f for fam in TEXT_FAMILIES for f in REP_SIGNALS[fam]]
    Xt = build_matrix(iids, labels, ftext, fsrc, text_fields)
    preds_t, prec_t, _ = oof_eval(["lr", "dt", "zero_one", "zero_median"], Xt, y_cls, strata, x_len)
    diag["p2_text_only_variant"] = {
        "note": "诊断用，不作门槛判定；P2 主判定仍用全特征集",
        "features": text_fields,
        "families": TEXT_FAMILIES,
        "precision": {k: prec_t[k] for k in ("lr", "dt", "zero_one", "zero_median")},
        "per_model_beats_both_zero": {
            "lr": bool(prec_t["lr"] > max(prec_t["zero_one"], prec_t["zero_median"])),
            "dt": bool(prec_t["dt"] > max(prec_t["zero_one"], prec_t["zero_median"])),
        },
        "confusion_lr": confusion(preds_t["lr"], y_cls),
        "confusion_dt": confusion(preds_t["dt"], y_cls),
    }

    # 2) 按仓库分组误差（最优模型）
    repo_arr = np.array([labels[i]["repo"] for i in iids])
    per_repo = {}
    for repo in sorted(set(repo_arr)):
        sel = repo_arr == repo
        per_repo[repo] = {
            "n": int(sel.sum()),
            "mean_m_true": round(float(m_raw[sel].mean()), 4),
            "exact_rate_best_model": round(float((preds[best_model][sel] == y_cls[sel]).mean()), 6),
            "exact_rate_zero_one": round(float((np.ones(sel.sum(), dtype=int) == y_cls[sel]).mean()), 6),
            "m_ge2_share": round(float((m_raw[sel] >= 2).mean()), 4),
        }
    diag["per_repo_error"] = per_repo

    # 3) 仓库身份可解释性：看特征矩阵在仓库间的差异（C/H 随快照规模变化）
    repo_means = {}
    for repo in sorted(set(repo_arr)):
        sel = repo_arr == repo
        repo_means[repo] = {"n": int(sel.sum()),
                            "n_fn_units_total_mean": round(float(np.mean([fsrc[i]["n_fn_units_total"] for i, s in zip(iids, sel) if s])), 1),
                            "c_hit_units_mean": round(float(np.mean([fsrc[i]["c_hit_units"] for i, s in zip(iids, sel) if s])), 1),
                            "t_n_chars_mean": round(float(np.mean([ftext[i]["t_n_chars"] for i, s in zip(iids, sel) if s])), 1)}
    diag["repo_signal_scale"] = {
        "note": "C 族随仓库规模差 34 倍（q2_features_NOTES §6.7），本表量化该跨仓库不可比性",
        "per_repo": repo_means,
    }

    # 4) 文件数 × m 诊断（全量 2294；回答「P2 失败能否归因于线上看不到文件数」）
    full = _load_jsonl(run_dir / "labels_full2294.jsonl")
    fm = np.array([r["m"]["S1"] for r in full], dtype=int)
    fg = np.array([r["n_gold_files"] for r in full], dtype=int)
    single, multi = fg == 1, fg >= 2

    def _bucket_counts(sel):
        """把 m 分到 m=0/1/2/3/m>=4 五档并**累加**（不是按不同值逐项覆盖）。"""
        out = {b: 0 for b in ("m=0", "m=1", "m=2", "m=3", "m>=4")}
        for v in fm[sel]:
            out["m>=4" if v >= 4 else f"m={int(v)}"] += 1
        assert sum(out.values()) == int(sel.sum())
        return out

    crosstab = {
        "all": _bucket_counts(np.ones(len(fm), bool)),
        "single_file": _bucket_counts(single),
        "multi_file": _bucket_counts(multi),
    }

    diag["m_vs_n_gold_files"] = {
        "note": "全量 2,294 题；Lite 300 的 n_gold_files 全为 1，故该关系只能在扩展样本上观察",
        "n_total": int(len(fm)),
        "n_single_file": int(single.sum()),
        "n_multi_file": int(multi.sum()),
        "multi_file_share": round(float(multi.mean()), 4),
        "mean_m_single_file": round(float(fm[single].mean()), 4),
        "mean_m_multi_file": round(float(fm[multi].mean()), 4),
        "median_m_single_file": float(np.median(fm[single])),
        "median_m_multi_file": float(np.median(fm[multi])),
        "n_m_ge2_total": int((fm >= 2).sum()),
        "n_m_ge2_from_multi_file": int(((fm >= 2) & multi).sum()),
        "share_m_ge2_from_multi_file": round(float(((fm >= 2) & multi).sum() / max((fm >= 2).sum(), 1)), 4),
        "n_m_ge4_total": int((fm >= 4).sum()),
        "n_m_ge4_from_multi_file": int(((fm >= 4) & multi).sum()),
        "spearman_n_gold_files_vs_m": None,  # 下方用与 P1 同一实现计算
        "m_dist_by_n_gold_files": crosstab,
        "lite300_n_gold_files_all_one": True,
        "implication": "多文件题贡献了全量 m>=2 题数的约一半；而 Lite 300 全为单文件，"
                       "故 P2/P3 的评价集结构上不含「多文件 => 目标多」这一最强来源。"
                       "若 P2 不过，不能推出「目标数在含多文件题的分布上也不可预测」。",
    }
    rng = np.random.default_rng(SEED)
    sm = spearman_with_perm(fg.astype(float), fm.astype(float), rng)
    diag["m_vs_n_gold_files"]["spearman_n_gold_files_vs_m"] = sm

    # 5) 零模型与启发式的混淆矩阵（便于核对精确率定义）
    diag["zero_and_heuristic_confusion"] = {
        "zero_one": confusion(preds["zero_one"], y_cls),
        "zero_median": confusion(preds["zero_median"], y_cls),
        "heuristic_len": confusion(preds["heuristic_len"], y_cls),
    }

    # 6) 全部代表量的完整 P1 表（含未入选次代表），供审计
    diag["p1_all_fields_screened"] = screen_all_fields(iids, m_raw, ftext, fsrc)

    # 7) 「能不能至少认出 m>=2」的二值诊断（不作门槛）
    #    P2 的精确率被 231/294 的单目标题主导；这里单独看多目标子集的检出率。
    diag["multi_target_detection"] = {
        "note": "不作门槛；仅说明「精确率低于零模型」是否同时意味着「完全认不出多目标题」",
        "n_m_ge2": int((m_raw >= 2).sum()),
        "n_m_eq1": int((m_raw == 1).sum()),
        "per_model": {
            k: {
                "recall_m_ge2": round(float((preds[k][m_raw >= 2] >= 2).mean()), 4),
                "false_pos_rate_on_m1": round(float((preds[k][m_raw == 1] >= 2).mean()), 4),
                "n_pred_m_ge2": int((preds[k] >= 2).sum()),
            }
            for k in ("lr", "dt")
        },
    }

    result = {
        "experiment": "002-multi-target-census / Q2 可预测性判定",
        "generated_by": "experiments/002-multi-target-census/code/predict.py",
        "prereg": "experiments/002-multi-target-census/README.md §5（判据/门槛/seed/超参冻结，未改动）",
        "inputs": {
            "labels": "runs/early-probes/002/20261108T0117-mtcensus/labels_lite300.jsonl",
            "labels_full": "runs/early-probes/002/20261108T0117-mtcensus/labels_full2294.jsonl (仅 n_gold_files×m 诊断)",
            "features_text": "runs/early-probes/002/20261108T0117-mtcensus/features_text.jsonl",
            "features_source": "runs/early-probes/002/20261108T0117-mtcensus/features_source.jsonl",
            "label_field": "m['S1']",
        },
        "frozen_constants": {
            "seed": SEED, "n_perm": N_PERM, "p1_rho_min": P1_RHO_MIN, "p1_alpha": P1_ALPHA,
            "p0_min_tasks": P0_MIN_TASKS, "p2_n_splits": P2_N_SPLITS, "p2_C": P2_C,
            "p2_max_iter": P2_MAX_ITER, "p2_tree_depth": P2_TREE_DEPTH, "p3_min_delta": P3_MIN_DELTA,
        },
        "implementation_constants_pre_run": {
            "class_merge": "min(m,4)", "strat_key": "min(m,5)",
            "p3_bins": P3_BINS, "p3_round": P3_ROUND,
            "rep_signals": REP_SIGNALS, "collinear_excluded": COLLINEAR_EXCLUDED,
            "scaling": "StandardScaler 在 pipeline 内，只在训练折 fit（LogisticRegression 对尺度敏感，属实现细节非调参）",
            "exact_match_definition": "多分类精确率 = 预测类别与真实类别完全相等的题数占比；真实取 min(m_S1,4)，预测取 min(round(期望),4)",
            "zero_models": "①恒预测 m=1；②恒预测训练折标签中位数（round-half-up），折外评估，与主模型同折",
        },
        "P0": p0,
        "P1": p1,
        "P2": p2,
        "P3": p3,
        "supplementary_diagnostics": diag,
    }
    result["criteria_summary"] = {
        "P0": p0["pass"], "P1": p1["pass"], "P2": p2["pass"], "P3": p3["pass"],
        "chain_stopped_at": (
            "P0" if not p0["pass"] else
            "P1" if not p1["pass"] else
            "P2" if not p2["pass"] else
            "P3" if not p3["pass"] else
            "none"),
    }

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["criteria_summary"], ensure_ascii=False))
    print("precision:", {k: v for k, v in p2["observed"]["precision"].items()}, "heur:", heur)
    print("delta_pp:", p3["observed"]["delta_pp"])
    print("wrote", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
