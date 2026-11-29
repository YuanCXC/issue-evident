"""137 在同一补漏名单里，把 token 留给实际执行的源码：零调用预检。

用户 2026-11-29 拟定协议（原文见 experiments/137-executable-source/README.md）：

  136 已证明作用域能补回全窗漏掉的函数。本轮测的是**候选已经找到了，让模型看到函数
  真正做了什么，能否多补回目标**。用户核对 136 中入池但未选中的 6 个目标：3 个完全
  没展示可执行语句（`MigrationExecutor.migrate`、`MatrixProperties.is_zero` 只有
  docstring，`_refine_reim` 只有注释），`LogXML.pytest_sessionfinish` 只展示了建目录；
  也有 `BoundWidget.choice_label` 这样的反例，完整函数只有一条 `return`，已展示仍漏选。

  137 两臂：
    A  复用 136 的原始源码片段与回复（不重新调用）
    B  同一候选、顺序、ID、每函数预算；跳过 docstring 与纯注释，优先展示可执行原文；
       函数体放得下就全部展示，放不下就保留开头和末尾的完整语句并标出省略区间；
       不生成摘要

  先零调用核对：两臂候选一致、B 的每函数源码 token 不超原额度、源码确实补到了原来只见
  文档或注释的函数。规则先冻结，金标只用于事后核对。

本脚本只重排源码、组装 B 提示、做三项核对与预算，**不调用任何模型**。

用法：
  python scripts/2026-11-29-s3-executable-source.py --stage precheck --limit 2
  python scripts/2026-11-29-s3-executable-source.py --stage precheck
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import io
import json
import sqlite3
import statistics
import sys
import time
import tokenize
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


S136 = _load("s137_136", "scripts/2026-11-29-s3-scope-supplement.py")
m = S136.m
S127 = S136.S127

EXPERIMENT = "137-executable-source"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
PRE136 = ROOT / "runs/s3-function-locator/136-scope-supplement/20261129T0014-precheck/tasks.jsonl"
ROW136 = ROOT / "runs/s3-function-locator/136-scope-supplement/20261129T0014-precheck/rows.jsonl"
RUN136 = ROOT / "runs/s3-function-locator/136-scope-supplement/20261129T0019-supp/rows.jsonl"

# ---- 冻结参数
N_TASK = 48
KEEP = S136.KEEP
FILL = S136.FILL
N_OUT = S136.N_OUT
INPUT_CAP = S136.INPUT_CAP
RSS_LIMIT = S136.RSS_LIMIT
HEAD_SHARE = 0.6
"""放不下时头部占（扣除标记后）剩余预算的比例（冻结）。"""
MODES = ("full", "split", "tail", "head", "clip", "none", "empty",
         "no_ast", "no_node")
MARK = "    ..."


def ts():
    return datetime.now().strftime("%Y%m%dT%H%M")


def line_tok(text):
    """与 136 逐行同口径：`tok("  " + 行)`。"""
    return S127.tok("  " + text.rstrip())


def marker_tok():
    return line_tok(MARK)


# ------------------------------------------------------------------ 源码定位
def file_lines(text):
    return text.splitlines()


def comment_only_lines(text):
    """纯注释行：该行除注释外没有别的内容。"""
    out = set()
    try:
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                row, col = t.start
                prefix = t.line[:col]
                if not prefix.strip():
                    out.add(row)
    except Exception:  # noqa: BLE001
        pass
    return out


def func_node(tree, start, end):
    """按 (lineno, end_lineno) 精确定位函数定义节点。"""
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.lineno == start and node.end_lineno == end:
                best = node
                break
    return best


def stmt_spans(node):
    """函数体内顶层语句的 (lineno, end_lineno)，跳过 docstring。"""
    spans = []
    for k, st in enumerate(node.body):
        if k == 0 and isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) \
                and isinstance(st.value.value, str):
            continue
        spans.append((st.lineno, st.end_lineno))
    return spans


def doc_span(node):
    if node.body and isinstance(node.body[0], ast.Expr) \
            and isinstance(node.body[0].value, ast.Constant) \
            and isinstance(node.body[0].value.value, str):
        return (node.body[0].lineno, node.body[0].end_lineno)
    return None


# ------------------------------------------------------------------ B 臂渲染
MARK = "    ..."
"""省略区间标记（短标记，小额度下才放得下）。"""


def render_exec(text, start, end, budget):
    """跳过 docstring 与纯注释，按语句给出可执行源码；放不下则留头尾并标省略。

    返回 (lines, info)。`info` 含 mode / tok / omitted / n_stmts / n_shown。

    `budget` = 用户冻结的每函数额度（`per_func_tok`），B 的每函数正文 token **不超过**它。
    136 的 A 臂用的是 `_raw_lines` 的「至少取一行」地板（首条非空行即使超额度也照取），
    故 A 有 **104** 个函数实耗略超额度；B 不采用该地板，一律硬守额度，连「标记 + 一行」
    都放不下时不出正文（`none`，计 291 个函数，其中含函数体本身只有注释的 8 个 `empty`）。

    规则（冻结，写定后未按读数调整）：
      ① 语句粒度 = 函数体顶层语句；docstring 整条丢弃；
      ② 空行与纯注释行不占预算、不展示；
      ③ 全部可执行语句放得下就全部展示（`full`）；
      ④ 放不下时插入标记 `...`（单独一行）：尾部按**完整语句**从末尾往前补；头部按
         **完整语句**从前往后补、不超过（扣除标记后）剩余额度的 `HEAD_SHARE`；中间标出
         省略的行号区间（`split`）。头部一条完整语句都放不下时，若首条语句本身放得下
         就只把它作为头部（`tail`）；只有头部放得下（`head`）；
      ⑤ 标记加首条语句都放不下、但首条语句里有行放得下时，按行填首条语句直到额度、再加标记
         （`clip`）；其余不出正文（`none`）；函数体只有 docstring 或只有注释时也不出正文（`empty`）；
      ⑦ 任何情况下本函数的正文 token **不超过** `budget`。
    """
    lines = file_lines(text)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [], {"mode": "no_ast", "tok": 0, "omitted": None,
                    "n_stmts": 0, "n_shown": 0, "doc_lines": 0, "code_lines": 0}
    node = func_node(tree, start, end)
    if node is None:
        return [], {"mode": "no_node", "tok": 0, "omitted": None,
                    "n_stmts": 0, "n_shown": 0, "doc_lines": 0, "code_lines": 0}
    doc = doc_span(node)
    spans = stmt_spans(node)
    com = comment_only_lines(text)
    chunks = []
    for a, b in spans:
        body = []
        for ln in range(a, b + 1):
            if ln < 1 or ln > len(lines):
                continue
            raw = lines[ln - 1]
            if not raw.strip() or ln in com:
                continue
            body.append("  " + raw.rstrip())
        if not body:
            continue
        chunks.append({"a": a, "b": b, "lines": body,
                       "tok": sum(line_tok(x) for x in body)})
    total = sum(c["tok"] for c in chunks)
    info = {"n_stmts": len(chunks), "n_shown": 0, "omitted": None, "tok": total,
            "doc_lines": (doc[1] - doc[0] + 1) if doc else 0, "code_lines": 0}

    if not chunks:
        info.update(mode="empty", tok=0)
        return [], info
    if total <= budget:
        info.update(mode="full", n_shown=len(chunks),
                    code_lines=len([x for c in chunks for x in c["lines"]]))
        return [x for c in chunks for x in c["lines"]], info

    mark_t = line_tok(MARK)
    remain = budget - mark_t
    out, used, mode = None, 0, None
    if remain > 2:
        head_budget = int(remain * HEAD_SHARE)
        head, hused, k = [], 0, 0
        while k < len(chunks):
            c = chunks[k]
            if hused + c["tok"] > head_budget:
                break
            head.append(c)
            hused += c["tok"]
            k += 1
        if not head:
            # 开头必须留下：首条完整语句即使超过 head_budget 也归入头部
            if chunks[0]["tok"] <= remain:
                head, hused, k = [chunks[0]], chunks[0]["tok"], 1

        def fill_tail(cap, start):
            tail, tused, j = [], 0, len(chunks) - 1
            while j >= start and tused + chunks[j]["tok"] <= cap:
                tail.insert(0, chunks[j])
                tused += chunks[j]["tok"]
                j -= 1
            return tail, tused, j

        tail, tused, j = fill_tail(remain - hused, k)
        if head or tail:
            body = [x for c in head for x in c["lines"]]
            if tail:
                if head:
                    info["omitted"] = [chunks[k]["a"], chunks[j]["b"]]
                    mode = "split"
                else:
                    info["omitted"] = [chunks[0]["a"], chunks[j]["b"]]
                    mode = "tail"
                body.append(MARK.rstrip())
                body += [x for c in tail for x in c["lines"]]
            else:
                info["omitted"] = [chunks[k]["a"], chunks[-1]["b"]]
                mode = "head"
                body.append(MARK.rstrip())
            out = body
            used = sum(line_tok(x) for x in body)
            info["n_shown"] = len(head) + len(tail)
    if out is None:
        # 标记 + 首条语句都放不下：按行填首条语句（仍加标记，`clip`）
        cap_lines = max(0, budget - mark_t)
        head_lines, husd = [], 0
        for x in chunks[0]["lines"]:
            if husd + line_tok(x) > cap_lines:
                break
            head_lines.append(x)
            husd += line_tok(x)
        if head_lines:
            body = head_lines + [MARK.rstrip()]
            out, used, mode = body, sum(line_tok(x) for x in body), "clip"
        else:
            out, used, mode = [], 0, "none"
        info["omitted"] = [chunks[0]["a"], chunks[-1]["b"]]
        info["n_shown"] = 0
    info["mode"] = mode
    info["tok"] = used
    info["code_lines"] = sum(1 for x in out if x.strip() != MARK.strip())
    return out, info



def entry_header(entry):
    return entry.split("\n", 1)[0]


# ------------------------------------------------------------------ 主流程
def a_exec_count(text, start, end, budget, world, path, doc, com):
    """按 136 的 `_raw_lines` 逐行走一遍，数出 A 实际展示的可执行行数与 token。

    `_raw_lines` 从 `start + 1` 起取行、跳过空行、在超预算处截断；**但第一条非空行
    即使超预算也照取**（源码里 `and used > 0` 的条件），这是 136 的下限规则，这里同规则
    复算，返回 (可执行行数, 展示行数, 实际 token)。
    """
    cnt, seen, used = 0, 0, 0
    for ln in range(start + 1, end + 1):
        raw = world.read_lines(path, ln, ln) or ""
        if not raw.strip():
            continue
        t = line_tok(raw)
        if used + t > budget and used > 0:
            break
        used += t
        seen += 1
        if doc and doc[0] <= ln <= doc[1]:
            continue
        if ln in com:
            continue
        cnt += 1
    return cnt, seen, used


def load_tasks():
    return [json.loads(l) for l in PRE136.open(encoding="utf-8") if l.strip()]


def stage_precheck(args):
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    tasks = load_tasks()
    run136 = {r["iid"]: r for r in
              (json.loads(l) for l in RUN136.open(encoding="utf-8") if l.strip())}
    row136 = {r["iid"]: r for r in
              (json.loads(l) for l in ROW136.open(encoding="utf-8") if l.strip())}

    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}
    todo = [t for t in tasks if t["iid"] not in done]
    if args.limit:
        todo = todo[: args.limit]

    print(f"stage=precheck tasks={len(todo)} keep={KEEP} fill={FILL} "
          f"head_share={HEAD_SHARE} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    built = []
    with rows_path.open("a", encoding="utf-8") as stream, \
            sqlite3.connect(P0.DB, uri=True) as conn:
        for n, task in enumerate(todo, 1):
            w = None
            try:
                iid = task["iid"]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                content = w.content
                prompt136 = task["prompts"]["supp"]
                cut = prompt136.index('{"issue"')
                head = prompt136[:cut]
                payload = json.loads(prompt136[cut:])
                old_functions = payload["functions"]
                meta = {mm["win"]: mm for mm in task["pool_meta"]}
                budget = task["per_func_tok"]

                functions, info_rows = [], []
                cache = {}
                for pos, mm in enumerate(task["pool_meta"], 1):
                    src = content.get(mm["path"], "")
                    if mm["path"] not in cache:
                        try:
                            tr = ast.parse(src)
                        except SyntaxError:
                            tr = None
                        cache[mm["path"]] = (tr, comment_only_lines(src))
                    tr, com = cache[mm["path"]]
                    nd = func_node(tr, mm["start"], mm["end"]) if tr is not None else None
                    doc = doc_span(nd) if nd is not None else None
                    a_c, a_seen, a_tok = a_exec_count(src, mm["start"], mm["end"], budget,
                                                      w, mm["path"], doc, com or set())
                    body, info = render_exec(src, mm["start"], mm["end"], budget)
                    hdr = entry_header(old_functions[pos - 1])
                    entry = hdr if not body else hdr + "\n" + "\n".join(body)
                    functions.append(entry)
                    info_rows.append({
                        "local": mm["local"], "win": mm["win"],
                        "qname": mm["qname"],
                        "mode": info["mode"], "src_tok": info["tok"],
                        "budget": budget, "cap": budget,
                        "n_stmts": info["n_stmts"],
                        "n_shown": info["n_shown"], "omitted": info["omitted"],
                        "doc_lines": info.get("doc_lines", 0),
                        "a_chars": len(old_functions[pos - 1]),
                        "b_chars": len(entry),
                        "a_lines": old_functions[pos - 1].count("\n"),
                        "b_lines": entry.count("\n"),
                        "a_exec_lines": a_c, "a_shown_lines": a_seen,
                        "a_src_tok": a_tok,
                        "b_code_lines": info["code_lines"],
                    })
                new_payload = {"issue": payload["issue"], "functions": functions}
                prompt137 = head + json.dumps(new_payload, ensure_ascii=False)

                # 三项核对
                assert [x["local"] for x in task["pool_meta"]] == \
                    list(range(1, len(task["pool_meta"]) + 1)), iid
                over = [x for x in info_rows if x["src_tok"] > x["budget"]]
                assert not over, (iid, over[:2])
                assert [entry_header(x) for x in functions] == \
                    [entry_header(x) for x in old_functions], iid

                row = {
                    "iid": iid, "n_func": task["n_func"],
                    "n_pool": len(task["pool_meta"]), "budget": budget,
                    "est_a": task["est"]["supp"], "est_b": m.estimate(prompt137),
                    "est_b_minus_a": m.estimate(prompt137) - task["est"]["supp"],
                    "a_exec_zero": sum(1 for x in info_rows if x["a_exec_lines"] == 0),
                    "a_exec_zero_fixed_b": sum(1 for x in info_rows
                                               if x["a_exec_lines"] == 0
                                               and x["b_code_lines"] > 0),
                    "a_exec_zero_still": sum(1 for x in info_rows
                                             if x["a_exec_lines"] == 0
                                             and x["b_code_lines"] == 0),
                    "b_src_tok": sum(x["src_tok"] for x in info_rows),
                    "b_over_budget": len(over),
                    "modes": {k: sum(1 for x in info_rows if x["mode"] == k)
                              for k in MODES},
                    "a_chars": sum(x["a_chars"] for x in info_rows),
                    "b_chars": sum(x["b_chars"] for x in info_rows),
                    "a_lines": sum(x["a_lines"] for x in info_rows),
                    "b_lines": sum(x["b_lines"] for x in info_rows),
                    "pool_targets": row136[iid]["pool_targets"],
                    "funcs": info_rows,
                }
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
                built.append({
                    "iid": iid, "n_func": task["n_func"],
                    "per_func_tok": budget, "keys": task["keys"],
                    "targets": task["targets"],
                    "targets_window": task["targets_window"],
                    "kept": task["kept"], "pool": task["pool"],
                    "pool_meta": task["pool_meta"],
                    "prompts": {"supp": prompt137},
                    "est": {"supp": m.estimate(prompt137)},
                    "prev136": {"recovered": run136[iid]["recovered"],
                                "recall10": run136[iid]["recall10"],
                                "kept_hit": run136[iid]["kept_hit"]},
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
    funcs = [f for r in rows for f in r["funcs"]]
    summary = {
        "experiment": EXPERIMENT, "stage": "precheck", "model_calls": 0,
        "tasks": len(rows), "keep": KEEP, "fill": FILL, "n_out": N_OUT,
        "head_share": HEAD_SHARE, "errors": errors,
        "pool_funcs": len(funcs),
        "modes": {k: sum(1 for f in funcs if f["mode"] == k)
                  for k in MODES},
        "src_tok": {"p50": p50(f["src_tok"] for f in funcs),
                    "max": max((f["src_tok"] for f in funcs), default=None),
                    "budget_p50": p50(f["budget"] for f in funcs),
                    "over_budget": sum(1 for f in funcs if f["src_tok"] > f["budget"]),
                    "over_cap": sum(1 for f in funcs if f["src_tok"] > f["cap"]),
                    "b_exceeds_a": sum(1 for f in funcs if f["src_tok"] > f["a_src_tok"]),
                    "b_under_a_p50": p50(f["src_tok"] - f["a_src_tok"] for f in funcs),
                    "a_src_tok_total": sum(f["a_src_tok"] for f in funcs),
                    "b_src_tok_total": sum(f["src_tok"] for f in funcs),
                    "a_over_budget": sum(1 for f in funcs if f["a_src_tok"] > f["budget"]),
                    "used_ratio_p50": p50(f["src_tok"] / max(1, f["budget"]) for f in funcs)},
        "a_exec_zero": sum(r["a_exec_zero"] for r in rows),
        "a_exec_zero_fixed_b": sum(1 for f in funcs
                                   if f["a_exec_lines"] == 0 and f["b_code_lines"] > 0),
        "a_exec_zero_still": sum(1 for f in funcs
                                 if f["a_exec_lines"] == 0 and f["b_code_lines"] == 0),
        "b_code_lines": {"p50": p50(f["b_code_lines"] for f in funcs),
                         "total": sum(f["b_code_lines"] for f in funcs)},
        "tasks_with_a_exec_zero": sum(1 for r in rows if r["a_exec_zero"]),
        "chars": {"a_total": sum(r["a_chars"] for r in rows),
                  "b_total": sum(r["b_chars"] for r in rows),
                  "ratio": round(sum(r["b_chars"] for r in rows)
                                 / max(1, sum(r["a_chars"] for r in rows)), 3)},
        "lines": {"a_total": sum(r["a_lines"] for r in rows),
                  "b_total": sum(r["b_lines"] for r in rows)},
        "estimate": {"a_p50": p50(r["est_a"] for r in rows),
                     "b_p50": p50(r["est_b"] for r in rows),
                     "b_max": max((r["est_b"] for r in rows), default=None),
                     "over_cap": sum(1 for r in rows if r["est_b"] > INPUT_CAP)},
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
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    stage_precheck(args)


if __name__ == "__main__":
    main()
