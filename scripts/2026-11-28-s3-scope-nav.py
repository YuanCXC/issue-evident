"""135 先判断要读哪个类或模块，再直接定位函数：零调用预检。

用户 2026-11-28 拟定协议（原文见 experiments/135-scope-nav/README.md）：

  134 的缓存显示按文件和限定名的外层作用域粗分，同一批 48 题每题中位约 **113 个作用域**、
  每个作用域中位 **3 个函数**；59 个窗内目标里 **39 个**所在作用域不超过 20 个函数、
  **47 个**不超过 40 个。真正要测的是**模型能否在不知道答案的情况下选到含目标的作用域**。

  135 两步：

    ① 为窗内所有类和模块级函数建清单：路径、类名、基类、文档字符串首句、成员签名；
       大类按源码顺序拆成每块至多 20 个函数，保留所属类信息；每个函数都有入口。
       第一次调用只选要读的作用域（**至多 4 个块，不输出函数名单**）。
    ② 程序取出所选块内全部函数的原始片段（**最多 80 个函数**），第二次调用直接选前 10。

  本轮**先只跑第一步**，沿用 134 的 48 题、共 48 次调用：主报所选块覆盖多少个窗内目标，
  单列覆盖范围与源码成本。覆盖 ≤ 36 就停；> 36 再发最多 48 次测正式 @10。

本脚本只建清单、组装第一步提示、算机械上限与预算，**不调用任何模型**。

用法：
  python scripts/2026-11-28-s3-scope-nav.py --stage precheck --limit 2
  python scripts/2026-11-28-s3-scope-nav.py --stage precheck
"""
from __future__ import annotations

import argparse
import ast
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


S134 = _load("s135_134", "scripts/2026-11-28-s3-frozen-groups.py")
S127 = S134.S127
m = S134.m
E = S134.E

EXPERIMENT = "135-scope-nav"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
PRE134 = ROOT / "runs/s3-function-locator/134-frozen-groups/20261128T1827-precheck/tasks.jsonl"

# ---- 冻结参数
N_TASK = 48
SEED = 20261128
BLOCK_CAP = 20
"""单块函数数上限（用户指定）。"""
PICK_BLOCKS = 4
"""第一步最多选几个块（用户指定）。"""
READ_CAP = 80
"""第二步最多读多少个函数的源码（用户指定，= 4 × 20）。"""
N_OUT = S134.N_OUT
INPUT_CAP = S134.INPUT_CAP
DOC_CHARS = 120
SIG_CHARS = 200
RSS_LIMIT = S134.RSS_LIMIT
MODULE_LABEL = "module-level"

TEXT_NAV = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and an inventory of the code blocks available in the selected files. A block is one "
    "class (or the module-level functions of one file), split so that no block holds more than "
    "{cap} functions. A block carries an id, its repository path, the class name (or "
    "\"module-level\"), the base classes, the first sentence of its docstring, and one line per "
    "member function with that function's id and signature. Every function of the window lives "
    "in exactly one block. Read the issue and the inventory, then choose the blocks whose "
    "functions are most likely to require edits for this issue. Choose at most {pick} blocks, "
    "most relevant first. Return one JSON object with one array named \"blocks\" holding only "
    "block ids, for example {{\"blocks\":[3,17]}}.\n"
)

TEXT_RANK = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and the source of the functions in the code blocks you chose. Every function carries "
    "an id, its repository path, its line span, its qualified name, its signature, and an "
    "excerpt of its source. The listing order carries no meaning. Read the issue and the "
    "functions, then choose the TEN functions most likely to require edits for this issue, most "
    "likely first. Choose only by id. Return one JSON object "
    "{\"functions\":[{\"id\":1},{\"id\":2}]}.\n"
)


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    return " ".join((text or "").split())[:limit]


def first_sentence(text):
    """文档字符串首句：按 `。` / `. ` / 换行切，压空白后截断。"""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    for mark in ("。", ". "):
        idx = flat.find(mark)
        if idx > 0:
            return clip(flat[: idx + 1], DOC_CHARS)
    return clip(flat, DOC_CHARS)


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = dotted(node.value)
        return f"{parent}.{node.attr}" if parent else None
    if isinstance(node, ast.Subscript):
        return dotted(node.value)
    return None


def sig_of(node):
    out = f"({ast.unparse(node.args)})"
    if node.returns is not None:
        out += f" -> {ast.unparse(node.returns)}"
    return out


# ------------------------------------------------------------------ 清单
def ast_index(text):
    """返回两个索引：

    `by_span`: `(lineno, end_lineno) -> {"sig", "class"}`，函数定义节点。
    `classes`: `[(name, lineno, end_lineno, bases_raw, doc)]`，全部 ClassDef。
    `mod_doc`: 模块文档字符串首句。
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}, [], ""
    by_span = {}
    classes = []

    def walk(node):
        for child in ast.walk(node):
            pass

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            classes.append({
                "name": node.name, "start": node.lineno, "end": node.end_lineno,
                "bases": [ast.unparse(b) for b in node.bases],
                "doc": first_sentence(ast.get_docstring(node) or ""),
            })
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            by_span[(node.lineno, node.end_lineno)] = {"sig": sig_of(node),
                                                      "name": node.name}
    return by_span, classes, first_sentence(ast.get_docstring(tree) or "")


def scope_key(path, qname):
    """外层作用域：限定名去掉最后一段；顶层函数统一归入 `module-level`。"""
    parts = qname.split(".")
    if len(parts) == 1:
        return (path, MODULE_LABEL)
    return (path, ".".join(parts[:-1]))


def build_blocks(paths, content, funcs):
    """把窗口函数按外层作用域分块，块内函数数不超过 BLOCK_CAP。

    `funcs`: `[{"id", "path", "qname", "start", "end"}]`，按窗口内 BM25 名次已排好。
    返回 (blocks, id_to_block, scopes)。

    规则（冻结）：
      ① 作用域 = `(path, qname 去掉最后一段)`；顶层函数归 `module-level`；
      ② 同一作用域内按源码行号排，每 BLOCK_CAP 个函数切一块；
      ③ 块 ID 按「文件在窗口中的首次出现顺序 → 作用域内首个函数的源码行号」编号；
      ④ 类块带类名、基类、文档首句；`module-level` 块带模块文档首句。
    """
    per_file = {}
    for f in funcs:
        per_file.setdefault(f["path"], []).append(f)
    id_to_block, blocks, scopes = {}, [], []
    for path in paths:
        if path not in per_file:
            continue
        by_span, classes, mod_doc = ast_index(content.get(path, ""))
        groups = {}
        for f in per_file[path]:
            groups.setdefault(scope_key(path, f["qname"]), []).append(f)
        ordered = sorted(groups.items(),
                         key=lambda kv: min(x["start"] for x in kv[1]))
        for (pp, scope_name), members in ordered:
            members.sort(key=lambda x: (x["start"], x["id"]))
            info = {"bases": [], "doc": ""}
            if scope_name != MODULE_LABEL:
                hits = [c for c in classes if c["name"] == scope_name
                        and any(c["start"] <= x["start"] <= c["end"] for x in members)]
                if hits:
                    hits.sort(key=lambda c: (c["start"], c["end"]))
                    info = {"bases": hits[0]["bases"], "doc": hits[0]["doc"]}
            else:
                info = {"bases": [], "doc": mod_doc}
            scopes.append({"path": pp, "scope": scope_name,
                           "kind": "module" if scope_name == MODULE_LABEL else "class",
                           "n_func": len(members)})
            for start in range(0, len(members), BLOCK_CAP):
                chunk = members[start:start + BLOCK_CAP]
                bid = len(blocks) + 1
                rows = []
                for x in chunk:
                    span = (x["start"], x["end"])
                    sig = by_span.get(span, {}).get("sig", "")
                    rows.append({"id": x["id"], "qname": x["qname"], "sig": sig,
                                 "start": x["start"], "end": x["end"]})
                    id_to_block[x["id"]] = bid
                blocks.append({
                    "block": bid, "path": pp,
                    "kind": "module" if scope_name == MODULE_LABEL else "class",
                    "name": scope_name, "bases": info["bases"], "doc": info["doc"],
                    "members": rows,
                    "part": start // BLOCK_CAP + 1,
                    "n_parts": (len(members) + BLOCK_CAP - 1) // BLOCK_CAP,
                })
    return blocks, id_to_block, scopes


def inventory_line(b):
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
        lines.append(f"    #{mm['id']} {shown}{mm['sig']}")
    return "\n".join(lines)


def build_nav_prompt(text, blocks):
    payload = {"issue": text, "block_count": len(blocks),
               "blocks": [inventory_line(b) for b in blocks]}
    return TEXT_NAV.format(cap=BLOCK_CAP, pick=PICK_BLOCKS) + \
        json.dumps(payload, ensure_ascii=False)


# ------------------------------------------------------------------ 主流程
def load_tasks():
    return [json.loads(l) for l in PRE134.open(encoding="utf-8") if l.strip()]


def best_block_coverage(targets, id_to_block, pick=PICK_BLOCKS):
    """机械上限：不调用模型时，贪心选 pick 个块最多能覆盖几个窗内目标。"""
    per_block = {}
    for t in targets:
        bid = id_to_block.get(t["win_rank"])
        if bid is not None:
            per_block.setdefault(bid, set()).add(t["win_rank"])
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
    tasks = load_tasks()
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [t for t in tasks if t["iid"] not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} block_cap={BLOCK_CAP} pick={PICK_BLOCKS} "
          f"read_cap={READ_CAP} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, task in enumerate(todo, 1):
            w = None
            try:
                iid = task["iid"]
                paths = []
                for k in task["keys"]:
                    if k[0] not in paths:
                        paths.append(k[0])
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                content = w.content
                meta, _c, bmf = w._p0.fn_index
                sc = bmf.score_query(terms)
                order = sorted(range(len(meta)),
                               key=lambda i: (-sc[i], meta[i]["path"], meta[i]["qname"]))
                fset = set(paths)
                win = [i for i in order
                       if meta[i]["path"] in fset and not P0._is_test_path(meta[i]["path"])]
                funcs = [{"id": pos, "path": meta[i]["path"], "qname": meta[i]["qname"],
                          "start": meta[i]["start"], "end": meta[i]["end"]}
                         for pos, i in enumerate(win, 1)]
                # 与 134 的窗口逐位一致：同一 15 文件、同一排序、同一非测试过滤
                assert [(f["path"], f["qname"]) for f in funcs] == \
                    [tuple(k) for k in task["keys"]], iid

                blocks, id_to_block, scopes = build_blocks(paths, content, funcs)
                assert len(id_to_block) == len(funcs), (iid, len(id_to_block), len(funcs))
                assert set(id_to_block) == set(range(1, len(funcs) + 1)), iid
                # 每块源码成本留到第一步跑完、按所选块现算（最多 80 个函数），
                # 预检不预读全窗源码，避免 48 × 891 次取行。
                for b in blocks:
                    b["start_ids"] = [x["id"] for x in b["members"]]
                    b["spans"] = [[b["path"], x["start"], x["end"]] for x in b["members"]]
                # 每块源码成本：按 127 的 `_raw_lines` 规则逐函数取行后求和
                budget = task["per_func_tok"]
                idx_of = {f["id"]: i for f, i in zip(funcs, win)}
                src_tok_of = {}
                for f in funcs:
                    _body, used, _cut = S127._raw_lines(meta, idx_of[f["id"]], w, budget)
                    src_tok_of[f["id"]] = used
                for b in blocks:
                    b["src_tok"] = sum(src_tok_of[x["id"]] for x in b["members"])
                sizes = {b["block"]: len(b["members"]) for b in blocks}
                targets = task["targets_window"]
                scope_size_of = {}
                for f in funcs:
                    scope_size_of[f["id"]] = next(
                        s["n_func"] for s in scopes
                        if s["path"] == f["path"]
                        and s["scope"] == scope_key(f["path"], f["qname"])[1])
                scope_le20 = sum(1 for t in targets
                                 if scope_size_of.get(t["win_rank"], 10 ** 9) <= 20)
                scope_le40 = sum(1 for t in targets
                                 if scope_size_of.get(t["win_rank"], 10 ** 9) <= 40)
                best, best_ids = best_block_coverage(targets, id_to_block)
                rng = random.Random(SEED + n)
                rand_cov = []
                keys_sorted = sorted(sizes)
                for _ in range(200):
                    pick = set(rng.sample(keys_sorted,
                                          min(PICK_BLOCKS, len(keys_sorted))))
                    rand_cov.append(sum(1 for t in targets
                                        if id_to_block.get(t["win_rank"]) in pick))
                nav = build_nav_prompt(text, blocks)
                per_target = []
                for t in targets:
                    bid = id_to_block.get(t["win_rank"])
                    per_target.append({
                        "win_rank": t["win_rank"], "group": t["group"],
                        "block": bid, "block_size": sizes.get(bid),
                        "scope_size": scope_size_of.get(t["win_rank"]),
                        "in_oracle": bid in best_ids})
                row = {
                    "iid": iid, "n_func": len(funcs), "n_files": len(paths),
                    "n_scopes": len(scopes),
                    "scope_size_p50": statistics.median(s["n_func"] for s in scopes),
                    "scope_size_max": max(s["n_func"] for s in scopes),
                    "scope_targets_le_20": scope_le20,
                    "scope_targets_le_40": scope_le40,
                    "n_blocks": len(blocks),
                    "block_size_p50": statistics.median(sizes.values()),
                    "block_size_max": max(sizes.values()),
                    "n_blocks_ge_pick": len(blocks) >= PICK_BLOCKS,
                    "n_targets_window": len(targets),
                    "oracle_pick4": best, "oracle_blocks": best_ids,
                    "random_pick4_mean": round(statistics.mean(rand_cov), 3),
                    "nav_estimate": m.estimate(nav), "nav_chars": len(nav),
                    "oracle_func_count": sum(sizes[b] for b in best_ids),
                    "oracle_src_tok": sum(blocks[b - 1]["src_tok"] for b in best_ids),
                    "targets": per_target,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid, "n_func": len(funcs),
                    "per_func_tok": task["per_func_tok"],
                    "targets": task["targets"], "keys": task["keys"],
                    "targets_window": targets,
                    "blocks": blocks,
                    "id_to_block": {str(k): v for k, v in id_to_block.items()},
                    "prompts": {"nav": nav},
                    "est": {"nav": m.estimate(nav)},
                })
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {task['iid']}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(RSS_LIMIT, task["iid"])
            if n == 1 or n % 8 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)} {task['iid']} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB {time.monotonic()-started:.0f}s",
                      flush=True)

    built_ids = {t["iid"] for t in built}
    if (outdir / "tasks.jsonl").exists():
        for line in (outdir / "tasks.jsonl").open(encoding="utf-8"):
            if line.strip():
                t = json.loads(line)
                if t["iid"] not in built_ids:
                    built.append(t)
    order = {t["iid"]: i for i, t in enumerate(tasks)}
    built.sort(key=lambda t: order.get(t["iid"], 999))
    (outdir / "tasks.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in built) + "\n",
        encoding="utf-8")

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    summarise(outdir, rows, built, errors, time.monotonic() - started)
    print(f"done {outdir} errors={errors}")


def summarise(outdir, rows, tasks, errors, elapsed):
    p50 = lambda xs: statistics.median(xs) if xs else None  # noqa: E731
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "seed": SEED, "block_cap": BLOCK_CAP,
        "pick_blocks": PICK_BLOCKS, "read_cap": READ_CAP, "n_out": N_OUT,
        "errors": errors,
        "n_func": {"p50": p50(r["n_func"] for r in rows),
                   "min": min(r["n_func"] for r in rows) if rows else None,
                   "max": max(r["n_func"] for r in rows) if rows else None},
        "n_blocks": {"p50": p50(r["n_blocks"] for r in rows),
                     "min": min(r["n_blocks"] for r in rows) if rows else None,
                     "max": max(r["n_blocks"] for r in rows) if rows else None,
                     "total": sum(r["n_blocks"] for r in rows)},
        "n_scopes": {"p50": p50(r["n_scopes"] for r in rows),
                     "min": min(r["n_scopes"] for r in rows) if rows else None,
                     "max": max(r["n_scopes"] for r in rows) if rows else None},
        "scope_size_p50": p50(r["scope_size_p50"] for r in rows),
        "scope_size_max": max((r["scope_size_max"] for r in rows), default=None),
        "block_size_p50": p50(r["block_size_p50"] for r in rows),
        "block_size_max": max((r["block_size_max"] for r in rows), default=None),
        "targets_window": sum(r["n_targets_window"] for r in rows),
        "scope_targets_le_20": sum(r["scope_targets_le_20"] for r in rows),
        "scope_targets_le_40": sum(r["scope_targets_le_40"] for r in rows),
        "oracle_pick4_total": sum(r["oracle_pick4"] for r in rows),
        "oracle_func_count_total": sum(r["oracle_func_count"] for r in rows),
        "oracle_src_tok": {"p50": p50(r["oracle_src_tok"] for r in rows),
                           "total": sum(r["oracle_src_tok"] for r in rows)},
        "random_pick4_mean_total": round(sum(r["random_pick4_mean"] for r in rows), 3),
        "nav_estimate": {"p50": p50(r["nav_estimate"] for r in rows),
                         "max": max((r["nav_estimate"] for r in rows), default=None),
                         "over_cap": sum(1 for r in rows
                                         if r["nav_estimate"] > INPUT_CAP)},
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
