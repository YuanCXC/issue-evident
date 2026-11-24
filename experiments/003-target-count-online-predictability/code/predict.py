"""实验 003：可预测性判定（Q2-A 与 Q2-B）。

严格按 experiments/003-target-count-online-predictability/README.md §5–§6 的
预注册判据、划分、超参、门槛执行。跑后不改。

用法：
  python predict.py --rundir runs/early-probes/003/<ts>-<hash>
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from itertools import combinations

import numpy as np

WS = "E:/Code_Personal/Subject/evident"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"

SEED = 20261108

# ---- 预注册冻结常量 ----
TEXT_FEATURES = [
    "t_n_chars", "t_n_nonempty_lines", "t_n_code_blocks", "t_n_paragraphs",
    "r_n_req_sentences", "r_n_modal_hits", "r_n_bullets", "r_n_numbered",
    "r_n_step_items", "r_step_sections",
    "f_n_traceback", "f_n_error_colon", "f_n_exception", "f_n_code_fences",
    "m_n_py_paths", "m_n_py_path_mentions", "m_n_dotted_uniq", "m_n_dotted_total",
]
SOURCE_FEATURES = [
    "n_issue_terms", "n_fn_units_total", "n_py_files",
    "c_hit_units", "c_hit_max_file_share", "c_hit_file_spread",
    "m_n_py_paths_in_snapshot", "m_n_py_paths_exact", "m_n_py_paths_suffix",
    "m_n_py_paths_basename",
    "h_idf_entropy", "h_idf_entropy_norm", "h_n_terms_df_pos", "h_fn_hit_ratio",
]
ALL_FEATURES = TEXT_FEATURES + SOURCE_FEATURES

# 门槛（预注册）
A_RECALL_MIN = 0.25
A_P1_PP = 5.0
A_P3_PP = 3.0
B_P1_PP = 5.0
B_P2_PP = 3.0
B_RECALL_MIN = 0.60
B_PREC_MIN = 0.60
B_P4_MIN_REPOS = 8
B_P4B_MIN_POSITIVE = 5


# ---------------------------------------------------------------------------
def load_jsonl(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        d = json.loads(line)
        if "error" not in d:
            out[d["iid"]] = d
    return out


def load_features(rundir):
    text = load_jsonl(os.path.join(rundir, "features_text.jsonl"))
    source = load_jsonl(os.path.join(rundir, "features_source.jsonl"))
    feats = {}
    for iid, t in text.items():
        s = source.get(iid)
        if s is None:
            continue
        row = {"iid": iid, "repo": t["repo"]}
        for k in TEXT_FEATURES:
            row[k] = t.get(k)
        for k in SOURCE_FEATURES:
            row[k] = s.get(k)
        feats[iid] = row
    return feats, len(text), len(source)


def load_labels():
    full = {}
    for line in open(os.path.join(R002, "labels_full2294.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        full[d["iid"]] = {
            "m": d["m"]["S1"],
            "n_gold_files": d["n_gold_files"],
            "n_hunks": d["n_hunks"],
            "n_s1_tie_hunks": d["n_s1_tie_hunks"],
            "n_hunks_unmappable": d["n_hunks_unmappable"],
            "n_hunks_class_fallback": d["n_hunks_class_fallback"],
            "repo": d["repo"],
        }
    return full


def bucket4(m):
    return 4 if m >= 4 else m


def bucket3(m):
    """{2,3,4+} 三分类；m<2 返回 None（不进 Q2-A 主任务）。"""
    if m < 2:
        return None
    return 3 if m >= 4 else m


def bucket_label(m):
    if m >= 4:
        return "4+"
    return str(m)


# ---------------------------------------------------------------------------
# 划分
# ---------------------------------------------------------------------------
def split_by_repo(iids_repo, seed=SEED, val_frac=0.4):
    """按 repo 分层随机划分 60/40，返回 dev/val 的 iid 集合。"""
    rng = np.random.RandomState(seed)
    by_repo = defaultdict(list)
    for iid, repo in iids_repo:
        by_repo[repo].append(iid)
    dev, val = [], []
    for repo in sorted(by_repo):
        xs = sorted(by_repo[repo])
        rng.shuffle(xs)
        k = int(round(len(xs) * val_frac))
        k = min(max(k, 1), max(len(xs) - 1, 1))
        val.extend(xs[:k])
        dev.extend(xs[k:])
    return set(dev), set(val)


# ---------------------------------------------------------------------------
# 统计工具
# ---------------------------------------------------------------------------
def exact_mcnemar_p(a, b):
    """配对二项检验（双尾），a/b 为「模型对」与「基线对」的逐题布尔。"""
    n01 = sum(1 for x, y in zip(a, b) if not x and y)
    n10 = sum(1 for x, y in zip(a, b) if x and not y)
    n = n01 + n10
    if n == 0:
        return 1.0
    k = min(n01, n10)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) * (0.5 ** n) * 2
    return min(1.0, p)


def confusion(y_true, y_pred, labels):
    cm = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(y_true, y_pred):
        cm[t][p] += 1
    return cm


def per_class_recall(y_true, y_pred, labels):
    out = {}
    for c in labels:
        tot = sum(1 for t in y_true if t == c)
        hit = sum(1 for t, p in zip(y_true, y_pred) if t == c and p == c)
        out[c] = {"n": tot, "hit": hit, "recall": (hit / tot) if tot else None}
    return out


def build_matrix(feats, iids, feature_names, repo_onehot_repos=None):
    """返回 (X, names)。None 用 0 填充（与 002 的 LR 差异来源，已记录）。"""
    names = list(feature_names)
    cols = {}
    for f in feature_names:
        cols[f] = np.array([_as_float(feats[i].get(f)) for i in iids], dtype=float)
    if feature_names:
        X = np.column_stack([cols[f] for f in feature_names])
    else:
        X = np.zeros((len(iids), 0))
    if repo_onehot_repos:
        oh = np.zeros((len(iids), len(repo_onehot_repos)))
        idx = {r: k for k, r in enumerate(repo_onehot_repos)}
        for j, i in enumerate(iids):
            r = feats[i]["repo"]
            if r in idx:
                oh[j, idx[r]] = 1.0
        X = np.hstack([X, oh]) if X.size else oh
        names += [f"repo::{r}" for r in repo_onehot_repos]
    return X, names


def _as_float(v):
    if v is None:
        return 0.0
    try:
        return float(v)
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Q2-A
# ---------------------------------------------------------------------------
def run_q2a(feats, labels, lite_ids):
    print("\n" + "=" * 78)
    print("Q2-A  已知是多文件任务（571）时，具体目标数能否预测")
    print("=" * 78)

    multi = [iid for iid, L in labels.items()
             if L["n_gold_files"] >= 2 and iid in feats]
    print(f"多文件子集：{len(multi)} 题（有特征 {sum(1 for i in multi if i in feats)}）")
    print(f"与 Lite 300 交集：{len(set(multi) & lite_ids)}")

    mdist = Counter(labels[i]["m"] for i in multi)
    print(f"m 分布：{dict(sorted(mdist.items()))}")

    if not multi:
        print("!! 该特征集覆盖的多文件题为 0（例如只喂了 Lite 300），Q2-A 无法执行。")
        return ({"skipped": "no multi-file tasks in feature coverage"},
                {"skipped": True, "reason": "no multi-file tasks in feature coverage",
                 "overall_pass": False})

    # 主任务：{}2,3,4+}，分母 = 该子集中 m>=2
    main_ids = [i for i in multi if labels[i]["m"] >= 2]
    print(f"主任务分母（m>=2）：{len(main_ids)}")
    if not main_ids:
        print("!! 多文件子集中没有 m>=2 的题，Q2-A 无法执行。")
        return ({"skipped": "no m>=2 in multi-file subset"},
                {"skipped": True, "reason": "no m>=2 in multi-file subset",
                 "overall_pass": False})
    main_y = [bucket_label(labels[i]["m"]) for i in main_ids]
    cy = Counter(main_y)
    print(f"主任务标签分布：{dict(cy)}")
    maj_label = cy.most_common(1)[0][0]
    maj_rate = cy[maj_label] / len(main_y)
    print(f"多数类基线（恒预测 {maj_label}）：{maj_rate:.4f}")

    aux_ids = list(multi)
    aux_y = [bucket_label(labels[i]["m"]) for i in aux_ids]
    caux = Counter(aux_y)
    aux_maj = caux.most_common(1)[0][0]
    aux_maj_rate = caux[aux_maj] / len(aux_y)
    print(f"辅助四分类分母 {len(aux_ids)}，多数类 {aux_maj} = {aux_maj_rate:.4f}")

    dev, val = split_by_repo([(i, labels[i]["repo"]) for i in multi])
    dev_main = [i for i in main_ids if i in dev]
    val_main = [i for i in main_ids if i in val]
    dev_aux = [i for i in aux_ids if i in dev]
    val_aux = [i for i in aux_ids if i in val]
    print(f"划分：dev {len(dev)} / val {len(val)}；"
          f"主任务 dev {len(dev_main)} / val {len(val_main)}")

    from sklearn.linear_model import LogisticRegression
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    def make_models():
        return {
            "lr": Pipeline([("sc", StandardScaler()),
                            ("clf", LogisticRegression(max_iter=3000, C=1.0,
                                                       random_state=SEED))]),
            "dt": DecisionTreeClassifier(max_depth=3, random_state=SEED),
            "rf": RandomForestClassifier(n_estimators=200, max_depth=6,
                                         random_state=SEED, n_jobs=1),
        }

    results = {}
    for task_name, tr_ids, te_ids, y_all in (
            ("main_3class", dev_main, val_main, main_y),
            ("aux_4class", dev_aux, val_aux, aux_y)):
        ymap = {i: bucket_label(labels[i]["m"]) for i in tr_ids + te_ids}
        y_tr = [ymap[i] for i in tr_ids]
        y_te = [ymap[i] for i in te_ids]
        Xtr, names = build_matrix(feats, tr_ids, ALL_FEATURES)
        Xte, _ = build_matrix(feats, te_ids, ALL_FEATURES)

        base_cnt = Counter(y_tr)
        base_label = base_cnt.most_common(1)[0][0]
        base_pred = [base_label] * len(te_ids)
        base_acc = sum(1 for t, p in zip(y_te, base_pred) if t == p) / len(y_te)

        # 仓库多数类基线（Q2-A 里仓库身份虽可用，但先看整体多数类）
        repo_maj = {}
        for i in tr_ids:
            repo_maj.setdefault(feats[i]["repo"], Counter())[ymap[i]] += 1
        repo_maj_label = {r: c.most_common(1)[0][0] for r, c in repo_maj.items()}
        glob_maj = base_label
        rbase_pred = [repo_maj_label.get(feats[i]["repo"], glob_maj) for i in te_ids]
        rbase_acc = sum(1 for t, p in zip(y_te, rbase_pred) if t == p) / len(y_te)

        entry = {
            "task": task_name,
            "n_train": len(tr_ids), "n_val": len(te_ids),
            "labels_in_val": dict(Counter(y_te)),
            "zero_model_global_majority": {"label": base_label, "acc": round(base_acc, 4)},
            "zero_model_repo_majority": {"acc": round(rbase_acc, 4)},
            "models": {},
        }
        print(f"\n[{task_name}] train {len(tr_ids)} val {len(te_ids)}  "
              f"全局多数类({base_label}) {base_acc:.4f}  仓库多数类 {rbase_acc:.4f}")

        for name, model in make_models().items():
            model.fit(Xtr, y_tr)
            pred = list(model.predict(Xte))
            acc = sum(1 for t, p in zip(y_te, pred) if t == p) / len(y_te)
            rec = per_class_recall(y_te, pred, sorted(set(y_tr) | set(y_te)))
            p_vs_glob = exact_mcnemar_p(
                [p == t for t, p in zip(y_te, pred)],
                [p == t for t, p in zip(y_te, base_pred)])
            p_vs_repo = exact_mcnemar_p(
                [p == t for t, p in zip(y_te, pred)],
                [p == t for t, p in zip(y_te, rbase_pred)])
            entry["models"][name] = {
                "acc": round(acc, 4),
                "delta_pp_vs_global": round((acc - base_acc) * 100, 2),
                "delta_pp_vs_repo": round((acc - rbase_acc) * 100, 2),
                "p_vs_global": p_vs_glob,
                "p_vs_repo": p_vs_repo,
                "per_class_recall": {k: v for k, v in rec.items()},
                "confusion": confusion(y_te, pred, sorted(set(y_tr) | set(y_te))),
                "pred_dist": dict(Counter(pred)),
            }
            print(f"  {name:3s} acc={acc:.4f}  Δ全局 {100*(acc-base_acc):+6.2f}pp "
                  f"(p={p_vs_glob:.2e})  Δ仓库 {100*(acc-rbase_acc):+6.2f}pp "
                  f"(p={p_vs_repo:.2e})")
            for c, r in rec.items():
                if r["n"]:
                    print(f"        {c}: recall {r['recall']:.3f} ({r['hit']}/{r['n']})")
        results[task_name] = entry

    # 强学习器上限诊断
    from sklearn.ensemble import RandomForestClassifier as RF
    ymap = {i: bucket_label(labels[i]["m"]) for i in dev_main + val_main}
    y_tr = [ymap[i] for i in dev_main]
    y_te = [ymap[i] for i in val_main]
    Xtr, _ = build_matrix(feats, dev_main, ALL_FEATURES)
    Xte, _ = build_matrix(feats, val_main, ALL_FEATURES)
    strong = RF(n_estimators=500, max_depth=None, random_state=SEED, n_jobs=1)
    strong.fit(Xtr, y_tr)
    pred = list(strong.predict(Xte))
    acc_strong = sum(1 for t, p in zip(y_te, pred) if t == p) / len(y_te)
    print(f"\n[上限诊断] 未剪枝 RF(500) 主任务 val acc = {acc_strong:.4f}")
    results["upper_bound_rf500_main"] = {
        "acc": round(acc_strong, 4),
        "note": "仅诊断用，不作判据",
    }

    # 判据
    best_name, best = max(results["main_3class"]["models"].items(),
                          key=lambda kv: kv[1]["acc"])
    base_glob = results["main_3class"]["zero_model_global_majority"]["acc"]
    base_repo = results["main_3class"]["zero_model_repo_majority"]["acc"]
    delta = (best["acc"] - base_glob) * 100
    rec2 = best["per_class_recall"].get("2", {}).get("recall") or 0.0
    rec3 = best["per_class_recall"].get("3", {}).get("recall") or 0.0

    # A-P3：按仓库分层后，相对「该仓库多数类」的提升
    repo_gain = _repo_stratified_gain(feats, labels, dev_main, val_main, ymap)

    a_p1 = delta >= A_P1_PP
    a_p2 = (rec2 >= A_RECALL_MIN) and (rec3 >= A_RECALL_MIN)
    a_p3 = repo_gain >= A_P3_PP
    verdict = {
        "A-P0_sample": len(main_ids) >= 100,
        "A-P1_acc_gain": {"value_pp": round(delta, 2), "threshold": A_P1_PP, "pass": a_p1},
        "A-P2_non_degenerate": {"recall_2": round(rec2, 4), "recall_3": round(rec3, 4),
                                "threshold": A_RECALL_MIN, "pass": a_p2},
        "A-P3_repo_stratified": {"value_pp": round(repo_gain, 2),
                                 "threshold": A_P3_PP, "pass": a_p3},
        "best_model": best_name,
        "global_majority_acc": base_glob,
        "repo_majority_acc": base_repo,
        "overall_pass": bool(len(main_ids) >= 100 and a_p1 and a_p2 and a_p3),
    }
    print("\n--- Q2-A 判据 ---")
    for k in ("A-P0_sample", "A-P1_acc_gain", "A-P2_non_degenerate", "A-P3_repo_stratified"):
        print(f"  {k}: {json.dumps(verdict[k], ensure_ascii=False)}")
    print(f"  overall_pass = {verdict['overall_pass']}")
    return results, verdict


def _repo_stratified_gain(feats, labels, dev_ids, val_ids, ymap):
    """每个仓库单独算：模型 acc − 该仓库多数类 acc，按 val 题数加权。"""
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    Xtr, _ = build_matrix(feats, dev_ids, ALL_FEATURES)
    y_tr = [ymap[i] for i in dev_ids]
    Xte, _ = build_matrix(feats, val_ids, ALL_FEATURES)
    y_te = [ymap[i] for i in val_ids]
    model = RandomForestClassifier(n_estimators=200, max_depth=6,
                                   random_state=SEED, n_jobs=1)
    model.fit(Xtr, y_tr)
    pred = list(model.predict(Xte))

    tr_by_repo = defaultdict(Counter)
    for i in dev_ids:
        tr_by_repo[feats[i]["repo"]][ymap[i]] += 1
    repo_maj = {r: c.most_common(1)[0][0] for r, c in tr_by_repo.items()}

    num = 0.0
    tot = 0
    for i, p, t in zip(val_ids, pred, y_te):
        r = feats[i]["repo"]
        base = repo_maj.get(r)
        if base is None:
            continue
        num += (p == t) - (base == t)
        tot += 1
    return (num / tot * 100) if tot else 0.0


# ---------------------------------------------------------------------------
# Q2-B
# ---------------------------------------------------------------------------
def run_q2b(feats, labels, lite_ids):
    print("\n" + "=" * 78)
    print("Q2-B  不知道真实文件数时，能否识别多目标任务（在线问题）")
    print("=" * 78)

    ids = [i for i, L in labels.items() if L["m"] >= 1 and i in feats]
    print(f"样本（m>=1 且有特征）：{len(ids)}")

    y2 = {"1": 0, "2": 1}
    yy = ["1" if labels[i]["m"] < 2 else "2" for i in ids]
    c = Counter(yy)
    print(f"二分类标签：{dict(c)}；多数类基线 = {max(c.values())/len(yy):.4f}")

    y4 = [bucket_label(labels[i]["m"]) for i in ids]
    c4 = Counter(y4)
    print(f"四分类标签：{dict(sorted(c4.items()))}；多数类 = {c4.most_common(1)[0][1]/len(y4):.4f}")

    dev, val = split_by_repo([(i, labels[i]["repo"]) for i in ids])
    print(f"划分：dev {len(dev)} / val {len(val)}；"
          f"val∩Lite300 = {len(val & lite_ids)}")
    assert len(dev & val) == 0

    from sklearn.linear_model import LogisticRegression
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    def run_binary(use_repo_onehot):
        dev_ids = sorted(dev)
        val_ids = sorted(val)
        repos = sorted({feats[i]["repo"] for i in dev_ids}) if use_repo_onehot else None
        Xtr, _ = build_matrix(feats, dev_ids, ALL_FEATURES, repos)
        Xte, _ = build_matrix(feats, val_ids, ALL_FEATURES, repos)
        y_tr = ["1" if labels[i]["m"] < 2 else "2" for i in dev_ids]
        y_te = ["1" if labels[i]["m"] < 2 else "2" for i in val_ids]

        tr_by_repo = defaultdict(Counter)
        for i in dev_ids:
            tr_by_repo[feats[i]["repo"]][("1" if labels[i]["m"] < 2 else "2")] += 1
        repo_maj = {r: c.most_common(1)[0][0] for r, c in tr_by_repo.items()}
        glob = Counter(y_tr).most_common(1)[0][0]

        b0 = [glob] * len(val_ids)
        b1 = [repo_maj.get(feats[i]["repo"], glob) for i in val_ids]
        acc0 = sum(1 for t, p in zip(y_te, b0) if t == p) / len(y_te)
        acc1 = sum(1 for t, p in zip(y_te, b1) if t == p) / len(y_te)

        out = {"n_dev": len(dev_ids), "n_val": len(val_ids),
               "B0_global_majority": {"label": glob, "acc": round(acc0, 4)},
               "B1_repo_majority": {"acc": round(acc1, 4)},
               "models": {}}
        models = {
            "lr": Pipeline([("sc", StandardScaler()),
                            ("clf", LogisticRegression(max_iter=3000, C=1.0,
                                                       random_state=SEED))]),
            "dt": DecisionTreeClassifier(max_depth=3, random_state=SEED),
            "rf": RandomForestClassifier(n_estimators=200, max_depth=6,
                                         random_state=SEED, n_jobs=1),
        }
        print(f"\n[Q2-B binary, repo_onehot={use_repo_onehot}] "
              f"B0 {acc0:.4f}  B1(repo) {acc1:.4f}")
        for name, model in models.items():
            model.fit(Xtr, y_tr)
            pred = list(model.predict(Xte))
            acc = sum(1 for t, p in zip(y_te, pred) if t == p) / len(y_te)
            tp = sum(1 for t, p in zip(y_te, pred) if t == "2" and p == "2")
            fp = sum(1 for t, p in zip(y_te, pred) if t == "1" and p == "2")
            fn = sum(1 for t, p in zip(y_te, pred) if t == "2" and p == "1")
            rec = tp / (tp + fn) if (tp + fn) else 0.0
            prec = tp / (tp + fp) if (tp + fp) else 0.0
            p_b1 = exact_mcnemar_p([p == t for t, p in zip(y_te, pred)],
                                   [p == t for t, p in zip(y_te, b1)])
            out["models"][name] = {
                "acc": round(acc, 4),
                "delta_pp_vs_B0": round((acc - acc0) * 100, 2),
                "delta_pp_vs_B1": round((acc - acc1) * 100, 2),
                "p_vs_B1": p_b1,
                "multi_recall": round(rec, 4),
                "multi_precision": round(prec, 4),
                "pred_multi_n": int(sum(1 for p in pred if p == "2")),
                "true_multi_n": int(sum(1 for t in y_te if t == "2")),
                "confusion": confusion(y_te, pred, ["1", "2"]),
            }
            print(f"  {name:3s} acc={acc:.4f} ΔB0 {100*(acc-acc0):+6.2f}pp "
                  f"ΔB1 {100*(acc-acc1):+6.2f}pp (p={p_b1:.2e})  "
                  f"recall(2)={rec:.3f} prec(2)={prec:.3f}")
        return out

    r_norepo = run_binary(False)
    r_repo = run_binary(True)

    # 四分类变体（辅助）
    dev_ids, val_ids = sorted(dev), sorted(val)
    Xtr, _ = build_matrix(feats, dev_ids, ALL_FEATURES)
    Xte, _ = build_matrix(feats, val_ids, ALL_FEATURES)
    ytr4 = [bucket_label(labels[i]["m"]) for i in dev_ids]
    yte4 = [bucket_label(labels[i]["m"]) for i in val_ids]
    base4 = Counter(ytr4).most_common(1)[0][0]
    acc4_zero = sum(1 for t in yte4 if t == base4) / len(yte4)
    rf4 = RandomForestClassifier(n_estimators=200, max_depth=6,
                                 random_state=SEED, n_jobs=1)
    rf4.fit(Xtr, ytr4)
    pred4 = list(rf4.predict(Xte))
    acc4 = sum(1 for t, p in zip(yte4, pred4) if t == p) / len(yte4)
    print(f"\n[Q2-B 四分类] 零模型({base4}) {acc4_zero:.4f}  RF200 {acc4:.4f} "
          f"Δ {100*(acc4-acc4_zero):+.2f}pp")

    # B-P4：分仓库一致
    best_name, best = max(r_norepo["models"].items(), key=lambda kv: kv[1]["acc"])
    per_repo = _per_repo_vs_b1(feats, labels, dev_ids, val_ids, best_name)
    n_non_negative = sum(1 for r in per_repo.values() if r["delta_pp_vs_B1"] >= 0)
    n_strictly_pos = sum(1 for r in per_repo.values() if r["delta_pp_vs_B1"] > 0)
    n_zero = sum(1 for r in per_repo.values() if r["delta_pp_vs_B1"] == 0)
    n_min5 = sum(1 for r in per_repo.values() if r["n"] >= 5)
    print(f"\n[Q2-B 分仓库 vs B1] 非负 {n_non_negative}/{len(per_repo)}  "
          f"严格为正 {n_strictly_pos}  恰好为 0 {n_zero}  (n>=5 的仓库 {n_min5} 个)")
    print("  注意：delta 恰为 0 表示模型输出与仓库多数类完全一致，不构成新信息。")
    for r, v in sorted(per_repo.items(), key=lambda kv: kv[1]["delta_pp_vs_B1"]):
        print(f"  {r:32s} n={v['n']:3d} model={v['acc_model']:.3f} "
              f"B1={v['acc_B1']:.3f} Δ={v['delta_pp_vs_B1']:+.1f}pp")

    b_p1 = best["delta_pp_vs_B0"] >= B_P1_PP
    b_p2 = best["delta_pp_vs_B1"] >= B_P2_PP
    b_p3 = (best["multi_recall"] >= B_RECALL_MIN and
            best["multi_precision"] >= B_PREC_MIN)
    b_p4 = n_non_negative >= B_P4_MIN_REPOS
    b_p4b = n_strictly_pos >= B_P4B_MIN_POSITIVE
    verdict = {
        "B-P0_split": {"val_overlap_dev": 0, "pass": True},
        "B-P0b_lite_overlap_reported": {"val_overlap_lite300": len(val & lite_ids),
                                        "note": "只报告不设门槛（Lite 300 ⊂ 全量 2294，"
                                                "任何按仓库划分都必然有交集）"},
        "B-P1_vs_B0": {"value_pp": best["delta_pp_vs_B0"], "threshold": B_P1_PP, "pass": b_p1},
        "B-P2_vs_B1": {"value_pp": best["delta_pp_vs_B1"], "threshold": B_P2_PP, "pass": b_p2},
        "B-P3_non_degenerate": {"recall": best["multi_recall"],
                                "precision": best["multi_precision"],
                                "threshold": B_RECALL_MIN, "pass": b_p3},
        "B-P4_repo_consistency": {"n_non_negative": n_non_negative,
                                  "n_repos": len(per_repo),
                                  "threshold": B_P4_MIN_REPOS, "pass": b_p4},
        "B-P4b_strictly_positive": {"n_strictly_positive": n_strictly_pos,
                                    "n_exactly_zero": n_zero,
                                    "threshold": B_P4B_MIN_POSITIVE, "pass": b_p4b},
        "best_model": best_name,
        "overall_pass": bool(b_p1 and b_p2 and b_p3 and b_p4 and b_p4b),
    }
    print("\n--- Q2-B 判据 ---")
    for k in ("B-P0_split", "B-P0b_lite_overlap_reported", "B-P1_vs_B0",
              "B-P2_vs_B1", "B-P3_non_degenerate", "B-P4_repo_consistency",
              "B-P4b_strictly_positive"):
        print(f"  {k}: {json.dumps(verdict[k], ensure_ascii=False)}")
    print(f"  overall_pass = {verdict['overall_pass']}")

    return {"binary_no_repo_onehot": r_norepo,
            "binary_with_repo_onehot": r_repo,
            "four_class": {"zero_acc": round(acc4_zero, 4),
                           "rf200_acc": round(acc4, 4),
                           "delta_pp": round((acc4 - acc4_zero) * 100, 2)},
            "per_repo_vs_B1": per_repo}, verdict


def _per_repo_vs_b1(feats, labels, dev_ids, val_ids, model_name):
    from sklearn.linear_model import LogisticRegression
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    Xtr, _ = build_matrix(feats, dev_ids, ALL_FEATURES)
    Xte, _ = build_matrix(feats, val_ids, ALL_FEATURES)
    y_tr = ["1" if labels[i]["m"] < 2 else "2" for i in dev_ids]
    y_te = ["1" if labels[i]["m"] < 2 else "2" for i in val_ids]
    models = {
        "lr": Pipeline([("sc", StandardScaler()),
                        ("clf", LogisticRegression(max_iter=3000, C=1.0,
                                                   random_state=SEED))]),
        "dt": DecisionTreeClassifier(max_depth=3, random_state=SEED),
        "rf": RandomForestClassifier(n_estimators=200, max_depth=6,
                                     random_state=SEED, n_jobs=1),
    }
    m = models[model_name]
    m.fit(Xtr, y_tr)
    pred = list(m.predict(Xte))

    tr_by_repo = defaultdict(Counter)
    for i in dev_ids:
        tr_by_repo[feats[i]["repo"]][("1" if labels[i]["m"] < 2 else "2")] += 1
    repo_maj = {r: c.most_common(1)[0][0] for r, c in tr_by_repo.items()}
    glob = Counter(y_tr).most_common(1)[0][0]

    agg = defaultdict(list)
    for i, p, t in zip(val_ids, pred, y_te):
        r = feats[i]["repo"]
        agg[r].append((p == t, repo_maj.get(r, glob) == t))
    out = {}
    for r, xs in agg.items():
        acc_m = sum(1 for a, b in xs if a) / len(xs)
        acc_b = sum(1 for a, b in xs if b) / len(xs)
        out[r] = {"n": len(xs), "acc_model": round(acc_m, 4),
                  "acc_B1": round(acc_b, 4),
                  "delta_pp_vs_B1": round((acc_m - acc_b) * 100, 2)}
    return out


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    args = ap.parse_args()

    feats, nt, ns = load_features(args.rundir)
    print(f"features: text {nt}, source {ns}, joined {len(feats)}")
    labels = load_labels()
    print(f"labels: {len(labels)}")
    lite_ids = {t["instance_id"] for t in
                json.load(open(LITE, encoding="utf-8"))["tasks"]}

    a_res, a_ver = run_q2a(feats, labels, lite_ids)
    b_res, b_ver = run_q2b(feats, labels, lite_ids)

    out_a = os.path.join(args.rundir, "q2a_results.json")
    out_b = os.path.join(args.rundir, "q2b_results.json")
    json.dump({"results": a_res, "verdict": a_ver}, open(out_a, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    json.dump({"results": b_res, "verdict": b_ver}, open(out_b, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n-> {out_a}\n-> {out_b}")

    print("\n" + "=" * 78)
    print("总结论")
    print("=" * 78)
    print(f"Q2-A overall_pass = {a_ver['overall_pass']}")
    print(f"Q2-B overall_pass = {b_ver['overall_pass']}")
    if a_ver["overall_pass"] and b_ver["overall_pass"]:
        print("→ 两者都过：可继续谈目标数量预测算法，但须在独立任务集复核。")
    elif a_ver["overall_pass"] and not b_ver["overall_pass"]:
        print("→ Q2-A 过、Q2-B 不过：条件已知时部分可预测，在线不可用，停止「预测 m」。")
    elif not a_ver["overall_pass"] and b_ver["overall_pass"]:
        print("→ Q2-A 不过、Q2-B 过：仅粗粒度二分类可用，只能作候选预算先验。")
    else:
        print("→ 两者都不过：按用户裁定停止「预测 m」路线，转向目标集合完整覆盖。")


if __name__ == "__main__":
    main()
