"""130 用同一接口下的实现差异定位函数：对照组构造 + 零调用预检。

用户 2026-11-27 指定：从 15 个文件里的类定义和继承关系直接构造对照组，绕开 129 依赖的
issue 锚点和调用链。要测的是**当两个实现都与 issue 相关时，把它们行为不同的地方并排给
千问，能否让它选对要改的那个**。

本脚本只做第一步与第二步（对照组构造 + 零调用预检），全程 **0 次模型调用**：

  对照组      只纳入能确认覆盖同一基类方法的实现，按基类方法的完整身份
              （基类方法所在 path + qname）分组。同名但无法确认继承关系的函数不并组。
  差异三类    ① 参数默认值  ② 传给 super() 的实参  ③ 返回 / 抛出的表达式
              每条差异保留两侧的源码行与行号。
  两臂共用集  两臂展示**同一批源码行**。A 按「函数」组织（每函数头部 + 该函数的差异行），
              B 按「差异项」并排组织（同一批行，两侧对照）。两臂行集合逐题核对必须一致。
  预算        渲染后按估计 token 截断，截断单位是**差异项**，两臂同步丢弃同一批项，
              因此行集合始终一致。项的排序冻结：含 issue 词项的优先，其后按
              （基类方法 path, 基类方法 qname, 项内最小行号）。

gold 只在计分阶段读取（起点筛选、分组、差异抽取、预算裁剪都不使用）。

用法：
  python scripts/2026-11-27-s3-impl-diff.py --limit 5
  python scripts/2026-11-27-s3-impl-diff.py
"""
from __future__ import annotations

import argparse
import ast
import gc
import importlib.util
import json
import sqlite3
import sys
import time
import warnings
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval130", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

m_spec = importlib.util.spec_from_file_location(
    "base130", ROOT / "scripts/2026-11-19-cross-file-search.py")
m = importlib.util.module_from_spec(m_spec)
m_spec.loader.exec_module(m)

EXPERIMENT = "130-interface-impl-diff"
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
HIT127 = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts/20261126-arms/rows.jsonl"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT

# ---- 冻结参数
INPUT_CAP = 100000
SOURCE_CAP = 60000
LINE_CHARS = 200
MAX_MEMBERS = 6
K10 = 10
RSS_LIMIT = 2400
CLIP_DEFAULT = 80
CLIP_EXPR = 160


def ts():
    from datetime import datetime
    return datetime.now().strftime("%Y%m%dT%H%M")


def clip(text, limit):
    text = " ".join((text or "").split())
    return text[:limit]


def tok(text):
    return m.estimate(text) - 128


def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


# ------------------------------------------------------------------ 差异抽取
def _unparse(node):
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001
        return ""


def signature_view(node):
    """{参数名: (默认值文本, 行号)}；`*args` / `**kwargs` 记 None 默认。"""
    a = node.args
    out = {}
    pos = [*a.posonlyargs, *a.args]
    defaults = [None] * (len(pos) - len(a.defaults)) + list(a.defaults)
    for arg, d in zip(pos, defaults):
        out[arg.arg] = (" ".join(_unparse(d).split()) if d is not None else None,
                        getattr(d, "lineno", arg.lineno))
    for arg, d in zip(a.kwonlyargs, a.kw_defaults):
        out[arg.arg] = (" ".join(_unparse(d).split()) if d is not None else None,
                        getattr(d, "lineno", arg.lineno))
    if a.vararg:
        out["*" + a.vararg.arg] = (None, a.vararg.lineno)
    if a.kwarg:
        out["**" + a.kwarg.arg] = (None, a.kwarg.lineno)
    return out


def super_calls(node):
    """[(行号, 实参文本列表)]，只认名字 `super`。"""
    out = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            f = child.func
            name = f.id if isinstance(f, ast.Name) else None
            if name != "super":
                continue
            args = [" ".join(_unparse(a).split()) for a in child.args]
            args += [f"{k.arg}={_unparse(k.value)}" for k in child.keywords if k.arg]
            out.append((child.lineno, args))
    out.sort()
    return out


def exit_exprs(node):
    """函数体里出现的返回 / 抛出表达式：[(行号, 'return'|'raise', 文本)]。"""
    out = []
    for child in ast.walk(node):
        if isinstance(child, ast.Return):
            text = " ".join(_unparse(child.value).split())
            out.append((child.lineno, "return", text))
        elif isinstance(child, ast.Raise):
            text = " ".join(_unparse(child.exc).split())
            out.append((child.lineno, "raise", text))
    out.sort()
    return out


def _line_at(source, ln):
    lines = source.splitlines()
    if 1 <= ln <= len(lines):
        return clip(lines[ln - 1], LINE_CHARS)
    return ""


def diff_pair(a, b, src_a, src_b):
    """两个成员函数之间的三类差异。a / b = {key, node, source, start}。

    返回 [{kind, a_row, a_text, b_row, b_text, a_line, b_line}]。
    行号 `*_row` 是绝对行号；`*_line` 是该行原始源码（`node` 的行号相对 src 首行，
    故取源码时用相对行号）。
    """
    items = []
    sa, sb = signature_view(a["node"]), signature_view(b["node"])
    off_a = a["start"] - 1
    off_b = b["start"] - 1
    for name in sorted(set(sa) & set(sb)):
        da, db = sa[name][0], sb[name][0]
        if da == db:
            continue
        items.append({
            "kind": "default",
            "a_row": off_a + sa[name][1], "a_text": f"{name}={da}" if da else f"{name}",
            "b_row": off_b + sb[name][1], "b_text": f"{name}={db}" if db else f"{name}",
            "a_line": _line_at(src_a, sa[name][1]),
            "b_line": _line_at(src_b, sb[name][1]),
        })
    ua, ub = super_calls(a["node"]), super_calls(b["node"])
    ta = ["super(" + ", ".join(x[1]) + ")" for x in ua]
    tb = ["super(" + ", ".join(x[1]) + ")" for x in ub]
    if ta != tb:
        la = ua[0][0] if ua else a["node"].lineno
        lb = ub[0][0] if ub else b["node"].lineno
        items.append({
            "kind": "super",
            "a_row": off_a + la, "a_text": " ; ".join(ta) if ta else "(无 super 调用)",
            "b_row": off_b + lb, "b_text": " ; ".join(tb) if tb else "(无 super 调用)",
            "a_line": _line_at(src_a, la) if ua else "",
            "b_line": _line_at(src_b, lb) if ub else "",
        })
    ea, eb = exit_exprs(a["node"]), exit_exprs(b["node"])
    texts_a = [(x[1], x[2]) for x in ea]
    texts_b = [(x[1], x[2]) for x in eb]
    if texts_a != texts_b:
        # 不按位置硬配对：取各自第一条「对方没有的」退出表达式，一条差异一条记录。
        xa = next((x for x in ea if (x[1], x[2]) not in texts_b), None)
        xb = next((x for x in eb if (x[1], x[2]) not in texts_a), None)
        ra = off_a + (xa[0] if xa else a["node"].lineno)
        rb = off_b + (xb[0] if xb else b["node"].lineno)
        items.append({
            "kind": "exit",
            "a_row": ra,
            "a_text": (f"{xa[1]} {xa[2]}" if xa else "(无此表达式)"),
            "b_row": rb,
            "b_text": (f"{xb[1]} {xb[2]}" if xb else "(无此表达式)"),
            "a_line": _line_at(src_a, xa[0]) if xa else "",
            "b_line": _line_at(src_b, xb[0]) if xb else "",
        })
    return items


# ------------------------------------------------------------------ 渲染
def item_key(it, base_key):
    text = f"{it['a_text']} {it['b_text']}"
    return (0 if (set(P0.tokenize_text(text)) & ITERMS) else 1,
            base_key[0], base_key[1], min(it["a_row"], it["b_row"]), it["kind"])


ITERMS: set[str] = set()


def render_headers(entry):
    """两臂逐字相同的函数清单：ID、路径、行跨、限定名、签名，顺序一致。"""
    return [f"[{f['n']}] {f['key'][0]}:{f['start']}-{f['end']} {f['key'][1]} :: {f['sig']}"
            for f in entry["funcs"]]


def render_arm_a(entry):
    """A：函数清单 + 按函数组织——每个函数的差异源码行放在该函数之后。"""
    lines = list(render_headers(entry))
    for f in entry["funcs"]:
        lines.append(f"--- function [{f['n']}] ---")
        for row, text in f["lines"]:
            lines.append(f"  {text}")
    return "\n".join(lines)


def render_arm_b(entry):
    """B：同一份函数清单 + 按差异项并排——同一批源码行，两侧对照。"""
    lines = list(render_headers(entry))
    for it in entry["items"]:
        lines.append(f"--- diff [{it['n']}] {it['kind']}: [{it['a']['n']}] vs [{it['b']['n']}] ---")
        lines.append(f"  [{it['a']['n']}] {it['a']['key'][0]}:{it['a']['row']}  {it['a']['line']}")
        lines.append(f"  [{it['b']['n']}] {it['b']['key'][0]}:{it['b']['row']}  {it['b']['line']}")
    return "\n".join(lines)


RANK_TEXT = (
    "You are locating the Python functions that must be edited to fix an issue. Below are the "
    "issue and a set of functions taken from the selected files. Each function carries an id, "
    "its repository path, its line span, its qualified name, its signature, and an excerpt of "
    "its source. Two variants of the same interface (implementations that override the same base "
    "method) are shown together. The listing order carries no meaning. Read the issue and the "
    "functions, then choose the TEN functions most likely to require edits for this issue, most "
    "likely first. Choose only by id. Return one JSON object {\"functions\":[{\"id\":1}]}.\n"
)


def build_prompt(text, body):
    return RANK_TEXT + json.dumps({"issue": text, "functions": body}, ensure_ascii=False)


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iids", default="")
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-precheck"
    outdir.mkdir(parents=True, exist_ok=True)
    rows_path = outdir / "rows.jsonl"
    if not rows_path.exists():
        rows_path.write_bytes(b"")
    done = {json.loads(l)["iid"] for l in rows_path.open(encoding="utf-8") if l.strip()}

    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    gold = E.load_gold(P0.lite_ids())
    hit127 = {}
    for line in HIT127.open(encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        hit127[r["iid"]] = {tuple(x) for x in r["arms"]["A"]["hit_keys"][:K10]}
    iids = sorted(prior)
    if args.iids:
        want = {x.strip() for x in args.iids.split(",") if x.strip()}
        iids = [x for x in iids if x in want]
    if args.limit:
        iids = iids[: args.limit]
    iids = [x for x in iids if x not in done]

    print(f"stage=impl-diff tasks={len(iids)} cap={INPUT_CAP} source_cap={SOURCE_CAP} "
          f"members={MAX_MEMBERS} model_calls=0", flush=True)
    started = time.monotonic()
    errors = 0
    peak = memguard.rss_mb()
    conn = sqlite3.connect(P0.DB, uri=True)
    with rows_path.open("a", encoding="utf-8") as stream:
        for n, iid in enumerate(iids, 1):
            w = repo = None
            try:
                r0 = prior[iid]
                files = list(r0["s1_10"]) + list(r0["extra"])
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                terms, text = P0.issue_terms(iid)
                global ITERMS
                ITERMS = set(terms)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                snap = w.snapshot_id
                allf = w.all_functions()
                fset = set(files)
                win = [f for f in allf
                       if f["path"] in fset and not P0._is_test_path(f["path"])]
                win.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                keys = [(f["path"], f["qname"]) for f in win]
                rank = {k: i + 1 for i, k in enumerate(keys)}

                repo = Repository(conn, snap, *identity(conn, snap))
                meta = {}
                for f in win:
                    c = repo.lookup.get((f["path"], f["qname"]), [])
                    if len(c) != 1:
                        continue
                    meta[(f["path"], f["qname"])] = {
                        "sid": c[0], "start": f["start"], "end": f["end"],
                        "qname": f["qname"], "path": f["path"],
                    }
                # 按基类方法的完整身份分组，只收能确认覆盖同一基类方法的实现
                groups = defaultdict(list)
                for key, mm in meta.items():
                    for base in repo.overrides.get(mm["sid"], ()):
                        b = repo.symbols[base]
                        groups[(b.path, b.name)].append(key)
                groups = {b: sorted(v) for b, v in groups.items() if len(v) >= 2}
                member_funcs = sorted({k for v in groups.values() for k in v})

                # ---- 逐组抽差异
                items = []
                for base_key in sorted(groups):
                    members = groups[base_key][:MAX_MEMBERS]
                    if len(members) < 2:
                        continue
                    views = []
                    for k in members:
                        mm = meta[k]
                        src = w.read_lines(mm["path"], mm["start"], mm["end"]) or ""
                        try:
                            tree = ast.parse(src.lstrip())
                        except SyntaxError:
                            continue
                        fn = None
                        for x in ast.walk(tree):
                            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                fn = x
                                break
                        if fn is None:
                            continue
                        first = (w.read_lines(mm["path"], mm["start"], mm["start"])
                                 or "").strip()
                        views.append({"key": k, "node": fn, "source": src,
                                      "start": mm["start"], "end": mm["end"],
                                      "sig": clip(first, 160)})
                    for i in range(len(views)):
                        for j in range(i + 1, len(views)):
                            for it in diff_pair(views[i], views[j],
                                                views[i]["source"], views[j]["source"]):
                                items.append({"base": base_key, "a": views[i]["key"],
                                              "b": views[j]["key"], **it})
                # 只保留**两侧都能取到原始源码行**的差异项：用户要求「每条差异保留两侧的
                # 源码和行号」，取不到行的一侧无法展示，整条不进入对照组。
                items = [it for it in items if it["a_line"] and it["b_line"]]
                items.sort(key=lambda it: item_key(it, it["base"]))

                # 函数编号：按窗口 BM25 序，**连续**编号 1..N（两臂逐条相同）。
                # 不直接用窗口名次，避免编号间距本身泄漏 BM25 名次。
                num = {k: i + 1 for i, k in
                       enumerate(sorted(member_funcs, key=lambda k: rank[k]))}
                row = {"iid": iid, "n_gold": len(targets), "n_window": len(keys),
                       "n_group": len(groups),
                       "n_member_func": len(member_funcs),
                       "n_item": len(items),
                       "member_funcs": [list(k) for k in member_funcs[:50]],
                       "groups": [{"base": list(b), "n": len(v),
                                   "members": [list(k) for k in v[:MAX_MEMBERS]]}
                                  for b, v in sorted(groups.items())[:30]]}

                # ---- 预算裁剪（单位=差异项，两臂同步）
                # 函数编号在 `build` 里按**该次保留的项**重新连续编号 1..N，保证
                # 提示里出现的编号恰好是 1..N，不会因为窗口里还有别的成员函数而出现空洞。
                def build(kept):
                    involved = {it[side] for it in kept for side in ("a", "b")
                                if it[f"{side}_line"]}
                    order = sorted(involved, key=lambda k: (rank[k], k))
                    numbering = {k: i + 1 for i, k in enumerate(order)}
                    funcs, seen = [], {}
                    for it in kept:
                        for side in ("a", "b"):
                            k = it[side]
                            line = it[f"{side}_line"]
                            if not line:
                                continue
                            if k not in seen:
                                seen[k] = {"n": numbering[k], "key": k,
                                           "start": meta[k]["start"],
                                           "end": meta[k]["end"],
                                           "sig": clip((w.read_lines(k[0], meta[k]["start"],
                                                                     meta[k]["start"]) or "").strip(),
                                                       160),
                                           "lines": {}}
                                funcs.append(seen[k])
                            seen[k]["lines"][it[f"{side}_row"]] = line
                    funcs.sort(key=lambda f: f["n"])
                    for f in funcs:
                        f["lines"] = sorted(f["lines"].items())
                    numbered = [{"n": f["n"], "key": list(f["key"]),
                                 "start": f["start"], "end": f["end"],
                                 "sig": f["sig"], "lines": f["lines"]}
                                for f in funcs]
                    pitems = [{"n": i, "kind": it["kind"],
                               "a": {"n": numbering[it["a"]], "key": list(it["a"]),
                                     "row": it["a_row"], "line": it["a_line"]},
                               "b": {"n": numbering[it["b"]], "key": list(it["b"]),
                                     "row": it["b_row"], "line": it["b_line"]}}
                              for i, it in enumerate(kept, 1)]
                    return numbered, pitems

                base_est = m.estimate(build_prompt(text, []))
                lo, hi, best = 0, len(items), None
                while lo <= hi:
                    mid = (lo + hi) // 2
                    funcs, pitems = build(items[:mid])
                    a = build_prompt(text, render_arm_a({"funcs": funcs}))
                    b = build_prompt(text, render_arm_b({"funcs": funcs, "items": pitems}))
                    est = max(m.estimate(a), m.estimate(b))
                    if est <= INPUT_CAP and est - base_est <= SOURCE_CAP:
                        best = (mid, funcs, pitems, est)
                        lo = mid + 1
                    else:
                        hi = mid - 1
                if best is None:
                    best = (0, build([])[0], [], base_est)
                kept_n, funcs, pitems, est = best
                kept = items[:kept_n]
                funct, pitems = build(kept)
                text_a = build_prompt(text, render_arm_a({"funcs": funct}))
                text_b = build_prompt(text, render_arm_b({"funcs": funct, "items": pitems}))
                lines_a = sorted({(f["key"][0], r) for f in funct
                                  for r, t in f["lines"] if t})
                lines_b = sorted({(it["a"]["key"][0], it["a"]["row"]) for it in pitems
                                  if it["a"]["line"]}
                                 | {(it["b"]["key"][0], it["b"]["row"]) for it in pitems
                                    if it["b"]["line"]})
                row.update({
                    "kept_item": kept_n,
                    "kept_func": len(funct),
                    "kept_lines": len(lines_a),
                    "kept_func_ranks": sorted(rank[tuple(f["key"])] for f in funct),
                    # 选题用的、与 gold 无关的量：两侧里至少有一侧窗口名次 > 10 的差异项数
                    "deep_item": sum(1 for it in kept
                                     if rank[it["a"]] > K10 or rank[it["b"]] > K10),
                    "lines_identical": lines_a == lines_b,
                    "est_a": m.estimate(text_a), "est_b": m.estimate(text_b),
                    "over_cap": max(m.estimate(text_a), m.estimate(text_b)) > INPUT_CAP,
                    "truncated": kept_n < len(items),
                })
                # ---- 计分：只在此时读 gold
                wg = targets & set(keys)
                miss = wg - hit127.get(iid, set())
                mem = set(member_funcs)
                miss_in = miss & mem
                shown = {k for k in miss_in
                         if any(it["a"] == k or it["b"] == k for it in kept)}
                row.update({
                    "window_gold": len(wg),
                    "miss127": [list(t) for t in sorted(miss)],
                    "miss_in_group": [list(t) for t in sorted(miss_in)],
                    "miss_shown": [list(t) for t in sorted(shown)],
                    "miss_in_no_show": [list(t) for t in sorted(miss_in - shown)],
                    "miss_shown_ranks": sorted(rank[t] for t in shown),
                    "hit_in_group": [list(t) for t in sorted(wg & mem & hit127.get(iid, set()))],
                    "hit_in_group_shown": [list(t) for t in sorted(
                        (wg & mem & hit127.get(iid, set()))
                        & {tuple(f["key"]) for f in funct})],
                    "group_ranks": sorted(rank[k] for k in mem if k in rank),
                })
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                stream.flush()
            except Exception as exc:  # noqa: BLE001
                errors += 1
                print(f"  ERROR {iid}: {type(exc).__name__}: {exc}", flush=True)
            finally:
                if repo is not None:
                    del repo
                if w is not None:
                    w.close()
                del w
                gc.collect()
            peak = max(peak, memguard.rss_mb())
            memguard.check(RSS_LIMIT, iid)
            if n == 1 or n % 20 == 0 or n == len(iids):
                print(f"  {n}/{len(iids)} {iid} errors={errors} "
                      f"rss={memguard.rss_mb():.0f}MiB peak={peak:.0f}MiB "
                      f"{time.monotonic()-started:.0f}s", flush=True)
    conn.close()

    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    if not rows:
        print("no rows")
        return
    out = {"experiment": EXPERIMENT, "tasks": len(rows), "errors": errors,
           "model_calls": 0, "input_cap": INPUT_CAP, "source_cap": SOURCE_CAP,
           "gold": sum(r["n_gold"] for r in rows),
           "window_gold": sum(r.get("window_gold") or 0 for r in rows),
           "groups": {"tasks_with_group": sum(1 for r in rows if r["n_group"]),
                      "total": sum(r["n_group"] for r in rows),
                      "member_func_total": sum(r["n_member_func"] for r in rows),
                      "member_func_median": sorted(r["n_member_func"] for r in rows)[len(rows) // 2],
                      "items_total": sum(r["n_item"] for r in rows)},
           "budget": {"over_cap": sum(1 for r in rows if r["over_cap"]),
                      "truncated": sum(1 for r in rows if r["truncated"]),
                      "lines_identical": sum(1 for r in rows if r["lines_identical"]),
                      "est_a_median": sorted(r["est_a"] for r in rows)[len(rows) // 2],
                      "est_a_max": max(r["est_a"] for r in rows)},
           "coverage": {"miss_in_group": sum(len(r["miss_in_group"]) for r in rows),
                        "miss_shown": sum(len(r["miss_shown"]) for r in rows),
                        "miss_in_no_show": sum(len(r["miss_in_no_show"]) for r in rows),
                        "hit_in_group": sum(len(r["hit_in_group"]) for r in rows),
                        "tasks_with_miss_in_group": sum(1 for r in rows if r["miss_in_group"]),
                        "tasks_with_miss_shown": sum(1 for r in rows if r["miss_shown"])},
           "elapsed_s": round(time.monotonic() - started, 1),
           "peak_rss_mb": round(peak, 1)}
    (outdir / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"done {outdir}")


if __name__ == "__main__":
    main()
