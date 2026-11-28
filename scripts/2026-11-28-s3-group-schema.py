"""133 用分组字段固定交付格式：零调用预检。

用户 2026-11-28 拟定协议（原文见 experiments/133-group-schema/README.md）：

  132 的缓存回放显示 A 臂 24 题里 **21 题只列了 3 个有效 ID**，发生在配额截断之前；
  按 A 每组实际交付量截取 B 后，B 的命中从 9 降到 6、交付从 223 降到 78，与 A 的
  6 命中 / 81 交付接近。故 133 先把**交付格式**固定：

    A  一次调用看到三组，分别返回 `group_1` / `group_2` / `group_3` 三个数组，长度 4 / 3 / 3
    B  每组一次调用，返回同名数组

  程序检查 ID 是否属于对应组、是否重复、数组是否达到配额。两臂保留相同源码、函数 ID、
  分组与名额。空槽如实计分，**不从已有排名补齐**。

  先用 **6 道未进入 132 的题**试 A，只看交付、不看召回；至少 5 道能完整交付后，
  再用 132 的原 24 题同批重跑 A、B，共 **96 次正式请求**。

本脚本只做选题、分组复用、四份提示组装与预算核对，**不调用任何模型**。

用法：
  python scripts/2026-11-28-s3-group-schema.py --stage precheck --limit 2
  python scripts/2026-11-28-s3-group-schema.py --stage precheck
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import random
import sqlite3
import statistics
import sys
import time
import warnings
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S132 = _load("s133_132", "scripts/2026-11-28-s3-file-groups.py")
S127 = S132.S127
m = S127.m
E = S127.E

EXPERIMENT = "133-group-schema"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
SOURCE = S132.SOURCE
RUN127 = S132.RUN127
PRE127 = S132.PRE127
PRE131 = S132.PRE131

# ---- 冻结参数（沿用 132）
N_GROUP = S132.N_GROUP
QUOTAS = S132.QUOTAS
N_OUT = S132.N_OUT
N_TASK = 24
N_PILOT = 6
SEED_PILOT = 20261128
SEED = S132.SEED
INPUT_CAP = S132.INPUT_CAP
SIG_CHARS = S132.SIG_CHARS
RSS_LIMIT = S132.RSS_LIMIT

TEXT_A = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the functions available in the selected files. The functions are split into "
    "{n} groups; each group lists the files it covers, and every function belongs to exactly "
    "one group. Every function carries an id, its repository path, its line span, its "
    "qualified name, its signature, and an excerpt of its source. The listing order carries no "
    "meaning. Each group carries a quota. Read the issue and the functions, then choose from "
    "each group exactly the number of functions given by that group's quota, most likely first. "
    "A function may be chosen once only, and only from its own group. Return one JSON object "
    "with one array per group, named \"group_1\", \"group_2\", \"group_3\" in that order; each "
    "array holds exactly the ids chosen from that group, in order. Every array must contain "
    "exactly that group's quota of ids; do not leave an array short. Return only ids, for "
    "example {{\"group_1\":[1,2],\"group_2\":[3],\"group_3\":[4]}}.\n"
)

TEXT_B = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the functions available in the selected files. Those functions are split into "
    "{n} groups in a larger listing; this request shows exactly ONE of those groups and the "
    "files it covers. Every function carries an id, its repository path, its line span, its "
    "qualified name, its signature, and an excerpt of its source. The listing order carries no "
    "meaning. The group carries a quota. Read the issue and the functions, then choose from "
    "this group exactly the number of functions given by its quota, most likely first. Return "
    "one JSON object with one array named \"group_{k}\" holding exactly "
    "{quota} ids chosen from this group, in order; do not leave it short. Return only ids, "
    "for example {{\"group_{k}\":[1,2]}}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


# ------------------------------------------------------------------ 132 缓存复用
PRE132 = ROOT / "runs/s3-function-locator/132-file-groups/20261128T0910-precheck/tasks.jsonl"


def payload_of(prompt):
    """从 132 的提示里取回 JSON 载荷（提示 = 一段说明 + 一个 JSON 对象）。

    说明文字里含有输出格式示例，故以 `{"issue"` 定位载荷起点，不能取第一个 `{`。
    """
    return json.loads(prompt[prompt.index('{"issue"'):])


def reuse132():
    """用 132 预检落盘的 24 题原样重建 133 的 A / B 提示。

    只替换说明文字，`functions` 块（源码逐字）、函数 ID、组号、组内顺序、名额
    全部取自 132 的 `tasks.jsonl`，因此与 132 的提示内容逐字相同。
    """
    if not PRE132.exists():
        return []
    out = []
    for line in PRE132.open(encoding="utf-8"):
        if not line.strip():
            continue
        t = json.loads(line)
        pa = payload_of(t["prompts"]["A"])
        text = pa["issue"]
        groups, blocks = [], {}
        for g in pa["groups"]:
            groups.append({"group": g["group"], "quota": g["quota"],
                           "files": g["files"], "n_files": len(g["files"]),
                           "n_func": len(g["functions"])})
            blocks[g["group"]] = g["functions"]
        # 校验：组信息与 132 任务记录一致，且三组 ID 合起来恰好覆盖窗口
        assert [g["quota"] for g in groups] == list(QUOTAS), t["iid"]
        for g in t["groups"]:
            assert len(blocks[g["group"]]) == g["n_func"], t["iid"]
        flat = [i for g in groups for i in t["ids_by_group"][str(g["group"])]]
        assert sorted(flat) == list(range(1, t["n_func"] + 1)), t["iid"]
        prompt_a = build_a(text, groups, blocks)
        prompts_b = {g["group"]: build_b(text, g, blocks[g["group"]]) for g in groups}
        est_a = m.estimate(prompt_a)
        est_b = [m.estimate(prompts_b[g["group"]]) for g in groups]
        out.append({
            "iid": t["iid"], "role": "formal", "n_func": t["n_func"],
            "per_func_tok": t["per_func_tok"], "targets": t["targets"],
            "keys": t["keys"], "targets_window": t["targets_window"],
            "groups": groups,
            "ids_by_group": t["ids_by_group"],
            "prompts": {"A": prompt_a,
                        "B": {str(g["group"]): prompts_b[g["group"]] for g in groups}},
            "est": {"A": est_a, "B": {str(g["group"]): est_b[g["group"] - 1]
                                      for g in groups}},
            "src_from_132": True,
        })
    out.sort(key=lambda t: t["iid"])
    return out


# ------------------------------------------------------------------ 选题
def pick_pilot(pre127, rows127):
    """6 道未进入 132 的题：132 的池（239 题）减去 132 抽中的 24 题。"""
    chosen132, _sel = S132.pick_tasks(pre127, rows127)
    pool132 = [iid for iid in sorted(pre127) if pre127[iid]["gold_in_window"] > 0]
    forbid = set(chosen132)
    if PRE131.exists():
        s = json.loads(PRE131.read_text(encoding="utf-8"))
        forbid |= set(s["chosen"]["miss"]) | set(s["chosen"]["hit"])
    elig = [iid for iid in pool132 if iid not in forbid]
    rng = random.Random(SEED_PILOT)
    pilot = sorted(rng.sample(sorted(elig), N_PILOT))
    return pilot, chosen132, {"pool132_minus_131": len(elig), "pilot": pilot,
                              "reused132": chosen132}


# ------------------------------------------------------------------ 提示
def build_a(text, groups, blocks_by_group):
    payload = {"issue": text,
               "groups": [{"group": g["group"], "quota": g["quota"], "files": g["files"],
                           "functions": blocks_by_group[g["group"]]} for g in groups]}
    return TEXT_A.format(n=N_GROUP) + json.dumps(payload, ensure_ascii=False)


def build_b(text, g, blocks, n_group=N_GROUP):
    payload = {"issue": text, "group": g["group"], "quota": g["quota"],
               "files": g["files"], "functions": blocks}
    return TEXT_B.format(n=n_group, k=g["group"], quota=g["quota"]) + \
        json.dumps(payload, ensure_ascii=False)


# ------------------------------------------------------------------ 主流程
def stage_precheck(args):
    """只对 6 道试跑题建快照；24 道正式题直接复用 132 缓存（源码逐字相同）。"""
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    rows127 = {json.loads(l)["iid"]: json.loads(l)
               for l in RUN127.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    pilot, chosen132, sel = pick_pilot(pre127, rows127)
    reused = reuse132()
    assert [t["iid"] for t in reused] == sorted(chosen132), (len(reused), len(chosen132))

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    iids = [i for i in pilot if i not in done]
    if args.limit:
        iids = iids[: args.limit]

    print(f"stage=precheck build={len(iids)} pilot={len(pilot)} formal={len(reused)} "
          f"quotas={list(QUOTAS)} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                s1_pos = {p: i for i, p in enumerate(files, 1)}
                targets = [tuple(t) for t in (gold[iid].get("targets") or [])]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                fset = set(files)
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                keys = [(meta[i]["path"], meta[i]["qname"]) for i in win]
                budget = rows127[iid]["per_func_tok"]

                heads, src, file_tok = [], [], {}
                for pos, i in enumerate(win, 1):
                    k = keys[pos - 1]
                    mm = meta[i]
                    body, used, _cut = S127._raw_lines(meta, i, w, budget)
                    first = (w.read_lines(k[0], mm["start"], mm["start"]) or "").strip()
                    heads.append(f"[{pos}] {k[0]}:{mm['start']}-{mm['end']} {k[1]} :: "
                                 f"{clip(first, SIG_CHARS)}")
                    src.append(body)
                    file_tok[k[0]] = file_tok.get(k[0], 0) + used

                groups = S132.group_files(file_tok, s1_pos)
                file_of = {k[0] for k in keys}
                gid_of_file = {p: g["group"] for g in groups for p in g["files"]}
                assert not (file_of - set(gid_of_file)), iid

                blocks_by_group, ids_by_group = {}, {}
                for g in groups:
                    gset = set(g["files"])
                    bids, bblocks = [], []
                    for pos, i in enumerate(win, 1):
                        if keys[pos - 1][0] in gset:
                            bids.append(pos)
                            bblocks.append("\n".join([heads[pos - 1]] + src[pos - 1]))
                    ids_by_group[g["group"]] = bids
                    blocks_by_group[g["group"]] = bblocks
                    g["n_func"] = len(bids)
                flat = [i for g in groups for i in ids_by_group[g["group"]]]
                assert sorted(flat) == list(range(1, len(win) + 1)), iid

                prompt_a = build_a(text, groups, blocks_by_group)
                prompts_b = {g["group"]: build_b(text, g, blocks_by_group[g["group"]])
                             for g in groups}
                est_a = m.estimate(prompt_a)
                est_b = [m.estimate(prompts_b[g["group"]]) for g in groups]

                rank_in_group = {}
                for g in groups:
                    for r, pos in enumerate(ids_by_group[g["group"]], 1):
                        rank_in_group[pos] = (g["group"], r, g["quota"])
                tgt_rows = []
                for t in targets:
                    if t not in keys:
                        continue
                    pos = keys.index(t) + 1
                    gg, rr, qq = rank_in_group[pos]
                    tgt_rows.append({"key": list(t), "win_rank": pos, "group": gg,
                                     "rank_in_group": rr, "quota": qq,
                                     "beyond_quota": rr > qq})

                row = {
                    "iid": iid, "role": "pilot",
                    "n_func": len(win), "n_files": len(file_of),
                    "per_func_tok": budget, "n_targets_window": len(tgt_rows),
                    "groups": [{"group": g["group"], "quota": g["quota"],
                                "n_files": g["n_files"], "n_func": g["n_func"]}
                               for g in groups],
                    "est_a": est_a, "est_b": est_b, "est_b_total": sum(est_b),
                    "over_cap": max([est_a] + est_b) > INPUT_CAP,
                    "targets": tgt_rows,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()

                built.append({
                    "iid": iid, "role": "pilot",
                    "n_func": len(win), "per_func_tok": budget,
                    "targets": [list(t) for t in targets],
                    "keys": [list(k) for k in keys],
                    "targets_window": tgt_rows,
                    "groups": [{"group": g["group"], "quota": g["quota"],
                                "files": g["files"], "n_func": g["n_func"]}
                               for g in groups],
                    "ids_by_group": {str(g["group"]): ids_by_group[g["group"]]
                                     for g in groups},
                    "prompts": {"A": prompt_a,
                                "B": {str(g["group"]): prompts_b[g["group"]]
                                      for g in groups}},
                    "est": {"A": est_a,
                            "B": {str(g["group"]): est_b[g["group"] - 1]
                                  for g in groups}},
                })
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 3 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    # 续跑时把上一轮已落盘的试跑题补回
    built_ids = {t["iid"] for t in built}
    prev_tasks_path = outdir / "tasks.jsonl"
    if prev_tasks_path.exists():
        for line in prev_tasks_path.open(encoding="utf-8"):
            if not line.strip():
                continue
            t = json.loads(line)
            if t["role"] == "pilot" and t["iid"] not in built_ids:
                built.append(t)

    tasks = built + reused
    order = {iid: i for i, iid in enumerate(pilot + sorted(chosen132))}
    tasks.sort(key=lambda t: order.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in tasks) + "\n", encoding="utf-8")

    # 正式题不重建快照，rows.jsonl 补上来自 132 缓存的统计行
    old = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    seen = {r["iid"] for r in old}
    with rows_path.open("a", encoding="utf-8") as stream:
        for t in reused:
            if t["iid"] in seen:
                continue
            stream.write(json.dumps({
                "iid": t["iid"], "role": "formal", "n_func": t["n_func"],
                "n_files": sum(g["n_files"] for g in t["groups"]),
                "per_func_tok": t["per_func_tok"],
                "n_targets_window": len(t["targets_window"]),
                "groups": [{"group": g["group"], "quota": g["quota"],
                            "n_files": g["n_files"], "n_func": g["n_func"]}
                           for g in t["groups"]],
                "est_a": t["est"]["A"], "est_b": list(t["est"]["B"].values()),
                "est_b_total": sum(t["est"]["B"].values()),
                "over_cap": False,
                "targets": t["targets_window"],
                "from_132_cache": True,
            }, ensure_ascii=False) + "\n")
    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, tasks, sel, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, sel, errors, elapsed):
    ok = [r for r in rows if r["n_func"] > 0]
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    pilot = [r for r in ok if r["role"] == "pilot"]
    formal = [r for r in ok if r["role"] == "formal"]
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks_total": len(rows), "pilot": len(pilot), "formal": len(formal),
        "seed": SEED, "seed_pilot": SEED_PILOT,
        "quotas": list(QUOTAS), "errors": errors, "selection": sel,
        "n_func": {"p50": p50(r["n_func"] for r in ok),
                   "min": min(r["n_func"] for r in ok),
                   "max": max(r["n_func"] for r in ok)},
        "group_func": {f"g{g}": {"p50": p50(r["groups"][g - 1]["n_func"] for r in ok)}
                       for g in (1, 2, 3)},
        "est": {"A": {"p50": p50(r["est_a"] for r in ok),
                      "max": max(r["est_a"] for r in ok)},
                "B_single": {"p50": p50(max(r["est_b"]) for r in ok),
                             "max": max(max(r["est_b"]) for r in ok)},
                "B_total": {"p50": p50(r["est_b_total"] for r in ok),
                            "max": max(r["est_b_total"] for r in ok)}},
        "est_roles": {
            "pilot_A_p50": p50(r["est_a"] for r in pilot),
            "formal_A_p50": p50(r["est_a"] for r in formal),
            "formal_B_total_p50": p50(r["est_b_total"] for r in formal)},
        "over_cap": sum(1 for r in ok if r["over_cap"]),
        "targets_window_total": sum(r["n_targets_window"] for r in ok),
        "targets_beyond_quota_total": sum(1 for r in ok for t in r["targets"]
                                          if t["beyond_quota"]),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def stage_summarise(args):
    outdir = Path(args.outdir)
    rows = [json.loads(l) for l in (outdir / "rows.jsonl").open(encoding="utf-8")
            if l.strip()]
    tasks = [json.loads(l) for l in (outdir / "tasks.jsonl").open(encoding="utf-8")
             if l.strip()]
    pre127 = {json.loads(l)["iid"]: json.loads(l)
              for l in PRE127.open(encoding="utf-8") if l.strip()}
    rows127 = {json.loads(l)["iid"]: json.loads(l)
               for l in RUN127.open(encoding="utf-8") if l.strip()}
    pilot, chosen132, sel = pick_pilot(pre127, rows127)
    prev = {}
    if (outdir / "summary.json").exists():
        prev = json.loads((outdir / "summary.json").read_text(encoding="utf-8"))
    summarise(outdir, rows, tasks, sel, prev.get("errors", 0),
              args.elapsed or prev.get("elapsed_s", 0.0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck", "summarise"))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--elapsed", type=float, default=0.0)
    args = ap.parse_args()
    if args.stage == "precheck":
        stage_precheck(args)
    else:
        stage_summarise(args)


if __name__ == "__main__":
    main()
