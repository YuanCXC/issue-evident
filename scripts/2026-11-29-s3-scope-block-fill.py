"""138 用前 7 个函数所在的作用域，补足 135 没选到的查阅块：零调用预检。

用户 2026-11-29 拟定协议（原文见 experiments/138-scope-block-fill/README.md）：

  137 改源码呈现后没有净增命中。现在更直接的缺口是，**还有 19 个目标从未进入补漏候选**。
  对齐 134–137 的缓存后：19 个池外目标里，1 个是 135 选到了正确作用域、却漏了同一作用域
  的另一块；8 个就在前 7 个函数所在的某个块里，只是 135 没选那个块。零调用回放中，保留
  135 的前 3 块、把第 4 块换成前 7 个函数中最先出现、尚未查阅的块，补漏候选覆盖从
  **14 增到 21**，原有 14 个都保住；块数不变，候选函数总数增加 **9.3%**。

  138 预检规则（冻结）：
    ① 前 7 个输出原样保留（134 全窗臂前 7 个，原顺序），前 3 个查阅块原样保留；
    ② 第 4 块换成「前 7 个函数中最先出现的、其所在块不在前 3 块内的那个块」；
       该块与旧第 4 块相同则等于不变；
    ③ 替换块沿用**旧第 4 块**的输入 token 预算（按 137 的源码呈现规则逐函数计），
       超预算就沿用原块；只有 2 个查阅块的题无第 4 块，原样沿用；
    ④ 源码呈现沿用 137 规则（跳过 docstring 与纯注释，放不下留头尾完整语句并标省略）。

  主报：同预算下能留下多少新增目标；137 已补回的 8 个目标是否仍在候选内。
  本脚本只组装候选与提示、做核对与预算，**不调用任何模型**。

用法：
  python scripts/2026-11-29-s3-scope-block-fill.py --iids a,b --outdir scratch/x --limit 4
  python scripts/2026-11-29-s3-scope-block-fill.py
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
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


S137 = _load("s138_137", "scripts/2026-11-29-s3-executable-source.py")
S136 = S137.S136
S135 = S136.S135
S127 = S137.S127
m = S137.m

EXPERIMENT = "138-scope-block-fill"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
PRE135 = S136.PRE135
RUN134 = S136.RUN134
RUN135 = S136.RUN135
RUN137 = ROOT / "runs/s3-function-locator/137-executable-source/20261129T1108-supp/rows.jsonl"
ROW137 = ROOT / "runs/s3-function-locator/137-executable-source/20261129T1102-precheck/rows.jsonl"
BREAK = ROOT / "runs/s3-function-locator/137-executable-source/20261129T1102-precheck/tasks.jsonl"

# ---- 冻结参数
KEEP = S136.KEEP
FILL = S136.FILL
N_OUT = S135.N_OUT
INPUT_CAP = S135.INPUT_CAP
SIG_CHARS = S135.SIG_CHARS
RSS_LIMIT = S135.RSS_LIMIT
N_BASE_BLOCKS = 3
"""保留的查阅块数（用户指定，前 3 块）。"""
TEXT_SUPP = S136.TEXT_SUPP


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def local_strip(entry):
    """去掉条目开头的 `[n] `，用于跨提示比对同一函数。"""
    return entry.split("] ", 1)[1] if entry.startswith("[") else entry


# ------------------------------------------------------------------ 输入
def load_prior():
    t135 = {json.loads(l)["iid"]: json.loads(l)
            for l in PRE135.open(encoding="utf-8") if l.strip()}
    r134 = {json.loads(l)["iid"]: json.loads(l)
            for l in RUN134.open(encoding="utf-8") if l.strip()}
    r135 = {json.loads(l)["iid"]: json.loads(l)
            for l in RUN135.open(encoding="utf-8") if l.strip()}
    row137 = {json.loads(l)["iid"]: json.loads(l)
              for l in ROW137.open(encoding="utf-8") if l.strip()}
    run137 = {json.loads(l)["iid"]: json.loads(l)
              for l in RUN137.open(encoding="utf-8") if l.strip()}
    t137 = {json.loads(l)["iid"]: json.loads(l)
            for l in BREAK.open(encoding="utf-8") if l.strip()}
    order = [json.loads(l)["iid"] for l in PRE135.open(encoding="utf-8") if l.strip()]
    return t135, r134, r135, row137, run137, t137, order


def kept_of(r134, iid):
    kept = []
    for vid in r134[iid]["arms"]["A"]["picks"][:KEEP]:
        if vid not in kept:
            kept.append(vid)
    return kept


def pick_blocks(task, nav, i2b, kept):
    """返回 (新块序列, 说明)。第 4 块按用户回放里那条规则替换。"""
    picked = list(nav["picked_blocks"])
    if len(picked) < N_BASE_BLOCKS:
        return picked, {"mode": "few_blocks", "repl": None, "old4": None}
    base = picked[:N_BASE_BLOCKS]
    old4 = picked[N_BASE_BLOCKS] if len(picked) > N_BASE_BLOCKS else None
    repl, from_win = None, None
    for vid in kept:
        bid = i2b.get(vid)
        if bid is not None and bid not in base:
            repl, from_win = bid, vid
            break
    if repl is None:
        return picked, {"mode": "no_unread_block", "repl": None, "old4": old4}
    new = base + [repl]
    mode = "same_as_old4" if (old4 is not None and repl == old4) else "replaced"
    return new, {"mode": mode, "repl": repl, "old4": old4, "from_win": from_win}


# ------------------------------------------------------------------ 主流程
def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    t135, r134, r135, row137, run137, t137, order = load_prior()
    got137 = {(iid, v) for iid, r in run137.items() for v in r["recovered"]}

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [iid for iid in order if iid not in done]
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        todo = [iid for iid in todo if iid in want]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} keep={KEEP} base_blocks={N_BASE_BLOCKS} "
          f"fill={FILL} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []

    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(todo, 1):
            w = None
            try:
                task, nav, row137i = t135[iid], r135[iid], row137[iid]
                kept = kept_of(r134, iid)
                i2b = {int(k): v for k, v in task["id_to_block"].items()}
                member = {}
                for blk in task["blocks"]:
                    for mm in blk["members"]:
                        member[mm["id"]] = (blk["path"], mm)
                tgt = {x["win_rank"] for x in task["targets_window"]}
                budget = task["per_func_tok"]

                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                content = w.content
                cache = {}

                def render_of(win):
                    path, mm = member[win]
                    src = content.get(path, "")
                    if path not in cache:
                        try:
                            tr = S137.ast.parse(src)
                        except SyntaxError:
                            tr = None
                        cache[path] = (tr, S137.comment_only_lines(src))
                    return S137.render_exec(src, mm["start"], mm["end"], budget)

                def block_tok(bid, exclude):
                    tot = 0
                    for vid in task["blocks"][bid - 1]["start_ids"]:
                        if vid in exclude:
                            continue
                        tot += render_of(vid)[1]["tok"]
                    return tot

                new_picked, how = pick_blocks(task, nav, i2b, kept)
                kset = set(kept)
                if how["mode"] == "replaced" and how["old4"] is not None:
                    tok_old4 = block_tok(how["old4"], kset)
                    tok_repl = block_tok(how["repl"], kset)
                    if tok_repl > tok_old4:
                        new_picked = list(nav["picked_blocks"])
                        how = {"mode": "over_budget_fallback", "repl": how["repl"],
                               "old4": how["old4"], "from_win": how["from_win"],
                               "tok_old4": tok_old4, "tok_repl": tok_repl}
                    else:
                        how["tok_old4"], how["tok_repl"] = tok_old4, tok_repl

                pool = []
                for bid in new_picked:
                    for vid in task["blocks"][bid - 1]["start_ids"]:
                        if vid not in kset and vid not in pool:
                            pool.append(vid)

                entries, info_rows = [], []
                for local, vid in enumerate(pool, 1):
                    path, mm = member[vid]
                    body, info = render_of(vid)
                    first = (w.read_lines(path, mm["start"], mm["start"]) or "").strip()
                    head = (f"[{local}] {path}:{mm['start']}-{mm['end']} "
                            f"{mm['qname']} :: {clip(first, SIG_CHARS)}")
                    entries.append(head if not body else head + "\n" + "\n".join(body))
                    info_rows.append({"local": local, "win": vid, "qname": mm["qname"],
                                      "path": path, "mode": info["mode"],
                                      "src_tok": info["tok"], "budget": budget,
                                      "code_lines": info["code_lines"]})

                prompt = TEXT_SUPP.format(fill=FILL) + json.dumps(
                    {"issue": text, "functions": entries}, ensure_ascii=False)

                # ---- 核对 ①：局部编号连续、每函数不超额度
                assert [x["local"] for x in info_rows] == list(range(1, len(pool) + 1)), iid
                over = [x for x in info_rows if x["src_tok"] > x["budget"]]
                assert not over, (iid, over[:2])
                # ---- 核对 ②：块序列与 137 相同时，候选必须与 137 逐位一致（去局部编号后比对）
                same = new_picked == list(nav["picked_blocks"])
                if same:
                    ref_entries = _functions_of(t137[iid]["prompts"]["supp"])
                    assert [local_strip(x) for x in entries] == \
                        [local_strip(x) for x in ref_entries], iid

                new_tgts = sorted(v for v in pool if v in tgt)
                base_tgts = row137i["pool_targets"]
                recovered_here = sorted(v for (j, v) in got137 if j == iid)
                still_ok = [v for v in recovered_here
                            if v in kset or v in set(pool)]

                row = {
                    "iid": iid, "n_func": task["n_func"],
                    "n_kept": len(kept), "kept_hit": len(tgt & kset),
                    "picked_135": nav["picked_blocks"],
                    "picked_138": new_picked, "how": how,
                    "fallback": how["mode"] in ("over_budget_fallback", "few_blocks",
                                                "no_unread_block"),
                    "n_cand_137": row137i["n_pool"], "n_cand_138": len(pool),
                    "base_pool_targets": base_tgts, "n_base_pool_targets": len(base_tgts),
                    "pool_targets": new_tgts, "n_pool_targets": len(new_tgts),
                    "new_targets": sorted(set(new_tgts) - set(base_tgts)),
                    "lost_targets": sorted(set(base_tgts) - set(new_tgts)),
                    "recovered_137_here": recovered_here,
                    "recovered_137_still": still_ok,
                    "src_tok": sum(x["src_tok"] for x in info_rows),
                    "src_tok_p50": statistics.median([x["src_tok"] for x in info_rows])
                    if info_rows else 0,
                    "est_137": row137i["est_b"], "est_138": m.estimate(prompt),
                    "chars": len(prompt),
                    "funcs": info_rows,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid, "n_func": task["n_func"],
                    "per_func_tok": budget, "keys": task["keys"],
                    "targets": task["targets"],
                    "targets_window": task["targets_window"],
                    "kept": kept, "pool": pool,
                    "picked_135": nav["picked_blocks"], "picked": new_picked,
                    "pool_meta": [{"local": x["local"], "win": x["win"],
                                   "qname": x["qname"], "path": x["path"],
                                   "start": member[x["win"]][1]["start"],
                                   "end": member[x["win"]][1]["end"]} for x in info_rows],
                    "prompts": {"supp": prompt},
                    "est": {"supp": m.estimate(prompt)},
                    "prev137": {"recovered": run137[iid]["recovered"],
                                "recall10": run137[iid]["recall10"],
                                "kept_hit": run137[iid]["kept_hit"]},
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
            if n == 1 or n % 8 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    built_ids = {t["iid"] for t in built}
    if (outdir / "tasks.jsonl").exists():
        for line in (outdir / "tasks.jsonl").open(encoding="utf-8"):
            if line.strip():
                t = json.loads(line)
                if t["iid"] not in built_ids:
                    built.append(t)
    pos = {iid: i for i, iid in enumerate(order)}
    built.sort(key=lambda t: pos.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in built) + "\n",
        encoding="utf-8")

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, built, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def _functions_of(prompt):
    cut = prompt.index('{"issue"')
    return json.loads(prompt[cut:])["functions"]


def summarise(outdir, rows, tasks, errors, elapsed):
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    n_rec137 = sum(len(r["recovered_137_here"]) for r in rows)
    n_rec137_ok = sum(len(r["recovered_137_still"]) for r in rows)
    new_t = sum(len(r["new_targets"]) for r in rows)
    lost_t = sum(len(r["lost_targets"]) for r in rows)
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "keep": KEEP, "fill": FILL, "n_out": N_OUT,
        "base_blocks": N_BASE_BLOCKS, "errors": errors,
        "block_pick": {m_: sum(1 for r in rows if r["how"]["mode"] == m_)
                       for m_ in ("replaced", "same_as_old4", "few_blocks",
                                  "no_unread_block", "over_budget_fallback")},
        "n_cand": {"base": sum(r["n_cand_137"] for r in rows),
                   "new": sum(r["n_cand_138"] for r in rows),
                   "p50": p50(r["n_cand_138"] for r in rows),
                   "min": min((r["n_cand_138"] for r in rows), default=None),
                   "max": max((r["n_cand_138"] for r in rows), default=None)},
        "pool_targets": {"base": sum(r["n_base_pool_targets"] for r in rows),
                         "new": sum(r["n_pool_targets"] for r in rows),
                         "new_targets": new_t, "lost_targets": lost_t,
                         "tasks_with_new": sum(1 for r in rows if r["new_targets"])},
        "recovered_137": {"total": n_rec137, "still_selectable": n_rec137_ok},
        "kept_hits": sum(r["kept_hit"] for r in rows),
        "targets_window": sum(len(r["base_pool_targets"]) + r["kept_hit"] +
                              len(r["lost_targets"]) for r in rows),
        "src_tok": {"base": p50(r["est_137"] for r in rows),
                    "new_total": sum(r["src_tok"] for r in rows),
                    "p50": p50(r["src_tok"] for r in rows)},
        "estimate": {"p50": p50(r["est_138"] for r in rows),
                     "max": max((r["est_138"] for r in rows), default=None),
                     "over_cap": sum(1 for r in rows if r["est_138"] > INPUT_CAP),
                     "total": sum(r["est_138"] for r in rows),
                     "total_137": sum(r["est_137"] for r in rows)},
        "planned_calls": len(tasks),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck",))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--iids", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    stage_precheck(args)


if __name__ == "__main__":
    main()
