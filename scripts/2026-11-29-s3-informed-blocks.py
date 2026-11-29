"""139 让作用域选择从一开始就知道前 7 个函数已经选了什么：零调用预检。

用户 2026-11-29 拟定协议（原文见 experiments/139-informed-blocks/README.md）：

  138 是选完四个块后，再机械替换第四块。139 把补漏目标提前到选块时，让模型直接判断还缺
  哪一段实现。用户核对 135、136 的缓存：188 个已选块里 **73 个**含有前 7 个函数中的成员；
  135 找到的 14 个可补目标中 **9 个**和某个已选函数在同一块。所以要排除的是**已选函数
  本身**，模型仍可查同一个块里的其他函数。

  139 只改选块输入：
    ① 复用 134 的前 7 个函数和 135 的完整块清单，在清单上标记哪些函数已经入选；
    ② 仍让千问选最多 4 块，目标改为「哪些块里的其他函数最值得查阅，可能补上当前名单
       遗漏的责任函数」；
    ③ 候选池 = 所选块内函数 − 已选 7 个（与 138 同基线），按 137 规则渲染；
       计分以**实际能展示源码**的候选为准。

  本脚本只组装清单提示、做三项核对与机械上限，**不调用任何模型**。

用法：
  python scripts/2026-11-29-s3-informed-blocks.py --stage precheck --limit 2
  python scripts/2026-11-29-s3-informed-blocks.py --stage precheck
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


S138 = _load("s139_138", "scripts/2026-11-29-s3-scope-block-fill.py")
S137 = S138.S137
S136 = S138.S136
S135 = S138.S135
m = S137.m

EXPERIMENT = "139-informed-blocks"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
PRE135 = S136.PRE135
RUN134 = S136.RUN134
RUN135 = S136.RUN135
RUN138 = ROOT / "runs/s3-function-locator/138-scope-block-fill/20261129T1218-supp/rows.jsonl"
PRE138 = ROOT / "runs/s3-function-locator/138-scope-block-fill/20261129T1213-precheck/rows.jsonl"

# ---- 冻结参数（沿用 135 / 138）
KEEP = S136.KEEP
FILL = S136.FILL
N_OUT = S135.N_OUT
BLOCK_CAP = S135.BLOCK_CAP
PICK_BLOCKS = S135.PICK_BLOCKS
INPUT_CAP = S135.INPUT_CAP
DOC_CHARS = S135.DOC_CHARS
SIG_CHARS = S135.SIG_CHARS
RSS_LIMIT = S135.RSS_LIMIT
MARK_SEL = "[selected]"

TEXT_NAV = (
    "You are locating the Python functions that must be edited to fix an issue. A previous step "
    "already selected some functions as the current answer; they are marked [selected] in the "
    "inventory below. Below are the issue and an inventory of the code blocks available in the "
    "selected files. A block is one class (or the module-level functions of one file), split so "
    "that no block holds more than {cap} functions. A block carries an id, its repository path, "
    "the class name (or \"module-level\"), the base classes, the first sentence of its docstring, "
    "and one line per member function with that function's id and signature. Every function of "
    "the window lives in exactly one block. Read the issue and the inventory, then choose at most "
    "{pick} blocks whose OTHER functions are most worth reading, because they may hold the "
    "responsible function that the current selection misses. Return one JSON object with one "
    "array named \"blocks\" holding only block ids, for example {{\"blocks\":[3,17]}}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def inventory_line(b, selected):
    """135 清单行 + 已选标记；带标记后仍必须可逐字还原 135 的无标记版本。"""
    head = f"[{b['block']}] {b['path']} :: {b['name']}"
    if b["bases"]:
        head += f" (bases: {', '.join(b['bases'])})"
    if b["n_parts"] > 1:
        head += f" [part {b['part']}/{b['n_parts']}]"
    if b["doc"]:
        head += f"\n    doc: {b['doc']}"
    lines = [head]
    for mm in b["members"]:
        shown = mm["qname"].rsplit(".", 1)[-1]
        tail = f"  {MARK_SEL}" if mm["id"] in selected else ""
        lines.append(f"    #{mm['id']} {shown}{mm['sig']}{tail}")
    return "\n".join(lines)


def build_nav_prompt(text, blocks, selected):
    payload = {"issue": text, "block_count": len(blocks),
               "blocks": [inventory_line(b, selected) for b in blocks]}
    return TEXT_NAV.format(cap=BLOCK_CAP, pick=PICK_BLOCKS) + \
        json.dumps(payload, ensure_ascii=False)


def strip_marks(line):
    return line.replace(f"  {MARK_SEL}", "")


# ------------------------------------------------------------------ 主流程
def load_prior():
    tasks = {json.loads(l)["iid"]: json.loads(l)
             for l in PRE135.open(encoding="utf-8") if l.strip()}
    r134 = {json.loads(l)["iid"]: json.loads(l)
            for l in RUN134.open(encoding="utf-8") if l.strip()}
    r135 = {json.loads(l)["iid"]: json.loads(l)
            for l in RUN135.open(encoding="utf-8") if l.strip()}
    order = [json.loads(l)["iid"] for l in PRE135.open(encoding="utf-8") if l.strip()]
    return tasks, r134, r135, order


def kept_of(r134, iid):
    kept = []
    for vid in r134[iid]["arms"]["A"]["picks"][:KEEP]:
        if vid not in kept:
            kept.append(vid)
    return kept


def oracle_pick(task, keep, pick=PICK_BLOCKS, showable=None):
    """贪心选 pick 个块，最大化「块内非已选目标」的覆盖；showable 给定时只算可展示目标。"""
    kset = set(keep)
    if showable is None:
        showable = set()
        filter_on = False
    else:
        filter_on = True
    per_block = {}
    for t in task["targets_window"]:
        vid = t["win_rank"]
        if vid in kset:
            continue
        if filter_on and vid not in showable:
            continue
        bid = int(task["id_to_block"][str(vid)])
        per_block.setdefault(bid, set()).add(vid)
    chosen, got = set(), set()
    for _ in range(pick):
        best, add = None, set()
        for bid, hits in per_block.items():
            if bid in chosen:
                continue
            gain = hits - got
            if len(gain) > len(add):
                best, add = bid, gain
        if best is None:
            break
        chosen.add(best)
        got |= add
    return len(got), sorted(chosen)


def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    tasks, r134, r135, order = load_prior()
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [iid for iid in order if iid not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} keep={KEEP} block_cap={BLOCK_CAP} "
          f"pick={PICK_BLOCKS} mark={MARK_SEL} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []

    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, iid in enumerate(todo, 1):
            w = None
            try:
                task = tasks[iid]
                keep = kept_of(r134, iid)
                kset = set(keep)
                blocks = task["blocks"]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                content = w.content
                budget = task["per_func_tok"]
                member = {mm["id"]: (b["path"], mm) for b in blocks for mm in b["members"]}

                prompt = build_nav_prompt(text, blocks, kset)

                # ---- 核对 ①：去掉标记后与 135 的清单逐字相同
                payload = json.loads(prompt[prompt.index('{"issue"'):])
                ref = json.loads(task["prompts"]["nav"][
                    task["prompts"]["nav"].index('{"issue"'):])
                assert [strip_marks(x) for x in payload["blocks"]] == ref["blocks"], iid
                assert payload["block_count"] == ref["block_count"], iid
                assert payload["issue"] == ref["issue"], iid
                # ---- 核对 ②：标记数 = 已选函数数，且每个标记都落在对应块里
                marked = [mm["id"] for b in blocks for mm in b["members"] if mm["id"] in kset]
                assert sorted(marked) == sorted(kset), (iid, marked, sorted(kset))
                # ---- 核对 ③：清单里每个函数恰好出现一次
                ids = [mm["id"] for b in blocks for mm in b["members"]]
                assert len(ids) == len(set(ids)) == task["n_func"], iid

                # 目标的可展示性：只渲染目标函数本身（每函数 137 规则）
                cache = {}
                showable = set()
                target_modes = {}
                for t in task["targets_window"]:
                    vid = t["win_rank"]
                    path, mm = member[vid]
                    src = content.get(path, "")
                    if path not in cache:
                        try:
                            tr = S137.ast.parse(src)
                        except SyntaxError:
                            tr = None
                        cache[path] = (tr, S137.comment_only_lines(src))
                    _body, info = S137.render_exec(src, mm["start"], mm["end"], budget)
                    target_modes[info["mode"]] = target_modes.get(info["mode"], 0) + 1
                    if info["code_lines"] > 0:
                        showable.add(vid)

                o_nom, b_nom = oracle_pick(task, keep)
                o_show, b_show = oracle_pick(task, keep, showable=showable)
                # 135 实际选的块在「只排除已选函数」口径下的覆盖
                i2b = {int(k): v for k, v in task["id_to_block"].items()}
                picked = r135[iid]["picked_blocks"]
                pool135 = []
                for bid in picked:
                    for vid in blocks[bid - 1]["start_ids"]:
                        if vid not in kset and vid not in pool135:
                            pool135.append(vid)
                tgt = {x["win_rank"] for x in task["targets_window"]}
                base_nom = sorted(tgt & set(pool135))
                base_show = sorted(tgt & set(pool135) & showable)

                row = {
                    "iid": iid, "n_func": task["n_func"], "n_blocks": len(blocks),
                    "n_selected": len(keep), "selected": keep,
                    "n_marked": len(marked),
                    "blocks_with_selected": sum(
                        1 for b in blocks if any(mm["id"] in kset for mm in b["members"])),
                    "n_targets_window": len(tgt),
                    "targets_showable": len(showable),
                    "target_modes": target_modes,
                    "pool135_targets_nominal": len(base_nom),
                    "pool135_targets_showable": len(base_show),
                    "oracle_pick4_nominal": o_nom, "oracle_blocks_nominal": b_nom,
                    "oracle_pick4_showable": o_show, "oracle_blocks_showable": b_show,
                    "est": m.estimate(prompt), "chars": len(prompt),
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid, "n_func": task["n_func"],
                    "per_func_tok": budget, "keys": task["keys"],
                    "targets": task["targets"],
                    "targets_window": task["targets_window"],
                    "kept": keep, "blocks": blocks,
                    "id_to_block": task["id_to_block"],
                    "targets_showable": sorted(showable),
                    "prompts": {"nav": prompt},
                    "est": {"nav": m.estimate(prompt)},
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


def summarise(outdir, rows, tasks, errors, elapsed):
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    modes = {}
    for r in rows:
        for k, v in r["target_modes"].items():
            modes[k] = modes.get(k, 0) + v
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "keep": KEEP, "fill": FILL, "n_out": N_OUT,
        "block_cap": BLOCK_CAP, "pick_blocks": PICK_BLOCKS, "mark": MARK_SEL,
        "errors": errors,
        "n_func": {"p50": p50(r["n_func"] for r in rows),
                   "min": min((r["n_func"] for r in rows), default=None),
                   "max": max((r["n_func"] for r in rows), default=None)},
        "n_blocks": {"p50": p50(r["n_blocks"] for r in rows),
                     "total": sum(r["n_blocks"] for r in rows)},
        "n_marked": {"total": sum(r["n_marked"] for r in rows),
                     "p50": p50(r["n_marked"] for r in rows),
                     "lt_keep": sum(1 for r in rows if r["n_marked"] < KEEP)},
        "blocks_with_selected": {"total": sum(r["blocks_with_selected"] for r in rows),
                                 "p50": p50(r["blocks_with_selected"] for r in rows),
                                 "tasks_zero": sum(1 for r in rows
                                                   if r["blocks_with_selected"] == 0)},
        "targets_window": sum(r["n_targets_window"] for r in rows),
        "targets_showable": sum(r["targets_showable"] for r in rows),
        "target_modes": modes,
        "pool135_targets": {"nominal": sum(r["pool135_targets_nominal"] for r in rows),
                            "showable": sum(r["pool135_targets_showable"] for r in rows)},
        "oracle_pick4": {"nominal": sum(r["oracle_pick4_nominal"] for r in rows),
                         "showable": sum(r["oracle_pick4_showable"] for r in rows)},
        "estimate": {"p50": p50(r["est"] for r in rows),
                     "max": max((r["est"] for r in rows), default=None),
                     "total": sum(r["est"] for r in rows),
                     "over_cap": sum(1 for r in rows if r["est"] > INPUT_CAP)},
        "planned_calls_step1": len(tasks),
        "elapsed_s": round(elapsed, 1),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="precheck", choices=("precheck",))
    ap.add_argument("--outdir", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    stage_precheck(args)


if __name__ == "__main__":
    main()
