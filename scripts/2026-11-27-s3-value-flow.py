"""129 跨函数的值追踪：起点筛选 + 两臂证据覆盖（零模型调用）。

用户 2026-11-27 指定（原话见 `experiments/129-value-flow-binding/README.md` 第 2 节）：

  验证能否沿着 issue 涉及的返回值、异常或状态变化，找到实际改变该值的函数。128 测的是函数
  内部如何呈现条件与结果；这次测的是**跨过一次调用后，能否确认前后说的是同一个值**。

两臂（同一批起点、同一跳数 / 源码行数 / 函数数上限，不生成新排名）：

  A  从同一起点按静态调用关系取证，沿用普通调用边（`repo.calls` 前向）。
  B  从同一起点只跟踪与观察值有关的边：核对调用点的**实参 → 形参**，或核对**被调函数的
     返回值 → 调用方实际使用的位置**。每段记录源码行号，歧义绑定记为未知。

起点筛选与两臂规则均在运行前冻结（见 README 第 4 / 5 节），gold 只在计分时读取。

用法：
  python scripts/2026-11-27-s3-value-flow.py --limit 3
  python scripts/2026-11-27-s3-value-flow.py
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
from collections import Counter, defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository, dotted  # noqa: E402

eval_spec = importlib.util.spec_from_file_location(
    "eval129", ROOT / "experiments/009-mechanism-library/code/evaluate.py")
E = importlib.util.module_from_spec(eval_spec)
eval_spec.loader.exec_module(E)

EXPERIMENT = "129-value-flow-binding"
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
RUNS = ROOT / "runs/s3-function-locator" / EXPERIMENT
HIT127 = ROOT / "runs/s3-function-locator/127-conditional-outcome-facts/20261126-arms/rows.jsonl"
K10 = 10

# ---- 冻结参数（运行前定死，不按读数调整）
ANCHOR_MAX = 8
MAX_HOPS = 2
MAX_FUNCS = 20
MAX_LINES = 40
RSS_LIMIT = 2400
GOLD_ONLY_AT_SCORING = True


def ts():
    from datetime import datetime
    return datetime.now().strftime("%Y%m%dT%H%M")


# ------------------------------------------------------------------ 窗口与 AST
def identity(conn, snapshot):
    row = conn.execute("SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?",
                       (snapshot,)).fetchone()
    if row is None:
        raise KeyError(f"snapshot {snapshot} not found")
    return row[0], row[1]


def func_identifiers(node):
    """函数体内出现的标识符（Name.id 与 Attribute 尾段）与形参名。"""
    out = set()
    a = node.args
    for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
        out.add(arg.arg)
    if a.vararg:
        out.add(a.vararg.arg)
    if a.kwarg:
        out.add(a.kwarg.arg)
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            out.add(child.id)
        elif isinstance(child, ast.Attribute):
            out.add(child.attr)
        elif isinstance(child, ast.arg):
            out.add(child.arg)
    return out


def params_of(node):
    """(位置形参名列表, 仅关键字形参名字典, *args 名, **kwargs 名)。"""
    a = node.args
    pos = [p.arg for p in a.posonlyargs] + [p.arg for p in a.args]
    kw = {p.arg: i for i, p in enumerate(a.kwonlyargs)}
    return pos, kw, (a.vararg.arg if a.vararg else None), (a.kwarg.arg if a.kwarg else None)


def node_lines(source, start, end, cap):
    """函数源码 (行号, 文本) 列表，最多 cap 行，只取非空行。"""
    out = []
    lines = source.splitlines()
    for ln in range(start, min(end, len(lines)) + 1):
        text = lines[ln - 1].rstrip()
        if not text.strip():
            continue
        out.append([ln, text])
        if len(out) >= cap:
            break
    return out


def expr_uses(node, name):
    """表达式里是否出现该标识符（Name.id 或 Attribute 尾段）。"""
    if node is None:
        return False
    for x in ast.walk(node):
        if isinstance(x, ast.Name) and x.id == name:
            return True
        if isinstance(x, ast.Attribute) and x.attr == name:
            return True
    return False


def changes_value(node, name):
    """该函数是否改写 tracked 值：返回 [(行号, 形态)]。

    形态（冻结）：
      rebind   该名字被重新赋值为非纯转发的表达式
      decide   该名字出现在 BoolOp / IfExp / 比较的判定里
      transform 该名字出现在复合 return / raise 表达式里（不是裸返回该名字）
    """
    out = []
    for child in ast.walk(node):
        if isinstance(child, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = []
            if isinstance(child, ast.Assign):
                targets = child.targets
            elif isinstance(child, ast.AugAssign):
                targets = [child.target]
            elif child.target is not None:
                targets = [child.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id == name:
                    # 纯转发 `x = name` 不算改写
                    v = child.value
                    if isinstance(v, ast.Name) and v.id == name:
                        continue
                    out.append([getattr(child, "lineno", 0), "rebind"])
        elif isinstance(child, ast.BoolOp):
            if any(expr_uses(v, name) for v in child.values):
                out.append([child.lineno, "decide"])
        elif isinstance(child, ast.IfExp):
            if expr_uses(child.test, name):
                out.append([child.lineno, "decide"])
        elif isinstance(child, ast.Compare):
            if expr_uses(child, name):
                out.append([child.lineno, "decide"])
        elif isinstance(child, (ast.Return, ast.Raise)):
            v = getattr(child, "value", None)
            if v is None or (isinstance(v, ast.Name) and v.id == name):
                continue
            if expr_uses(v, name):
                out.append([child.lineno, "transform"])
    seen, uniq = set(), []
    for ln, kind in sorted(out):
        if (ln, kind) in seen:
            continue
        seen.add((ln, kind))
        uniq.append([ln, kind])
    return uniq


# ------------------------------------------------------------------ 起点筛选
def screen_points(node, anchors):
    """返回 (候选列表, 说明)。候选 = (函数内语句行号, 类型, 细节)。

    C1 调用点：语句是 ast.Call，任一实参表达式里出现锚点名
    R1 观察点：语句是 Return / Raise，其值表达式里出现锚点名
    """
    cands = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            args = list(child.args) + [k.value for k in child.keywords]
            for a in args:
                for t in anchors:
                    if expr_uses(a, t):
                        cands.append((child.lineno, "C1", t))
                        break
        elif isinstance(child, (ast.Return, ast.Raise)):
            v = getattr(child, "value", None)
            for t in anchors:
                if expr_uses(v, t):
                    cands.append((child.lineno, "R1", t))
                    break
    uniq = sorted({c for c in cands})
    return uniq


# ------------------------------------------------------------------ 两臂
def _merge(ev, key_of):
    """同一函数只留一条证据：保留跳数最小者，跳数相同保留先到的。"""
    out, seen = [], {}
    for e in ev:
        k = key_of(e)
        if k in seen:
            continue
        seen[k] = len(out)
        out.append(e)
    out.sort(key=lambda e: (e["hop"], e["key"]))
    return out[:MAX_FUNCS]


def arm_a(repo, starts, window_sids, sid_key, node_of, source_of):
    """普通调用边前向 BFS，hops ≤ MAX_HOPS，函数总数 ≤ MAX_FUNCS，每函数 ≤ MAX_LINES 行。"""
    ev = []
    for st in starts:
        dist = {st["sid"]: 0}
        q = deque([st["sid"]])
        while q:
            cur = q.popleft()
            d = dist[cur]
            key = sid_key.get(cur)
            if key is not None:
                lines = node_lines(source_of[key[0]], repo.symbols[cur].start,
                                   repo.symbols[cur].end, MAX_LINES)
                ev.append({"key": list(key), "hop": d, "kind": "call",
                           "lines": lines, "verified": False, "binds": [],
                           "change": [], "name": ""})
            if d >= MAX_HOPS:
                continue
            for nxt in sorted(repo.calls[cur]):
                if nxt in dist or nxt not in window_sids:
                    continue
                dist[nxt] = d + 1
                q.append(nxt)
    return _merge(ev, lambda e: tuple(e["key"]))


def arm_b_one(repo, start_sid, start_name, window_sids, sid_key, node_of, source_of):
    """单起点：只走与观察值有关的边。三条边全部要求可核对，核不上记 `unknown`。

    E1 实参 → 形参     调用点把 tracked 名字当实参传出去，落点是被调函数的对应形参
    E2 返回值 → 使用位置  被调函数的返回值被调用方的某个位置接收（赋值目标 / 返回 / 裸调用）
    E3 接收位置 → 返回值  调用方用赋值把被调函数的返回值接成一个本地名（反向同一条边）

    状态：`(sid, name)`。`name == RET` 表示「sid 的返回值」。
    """
    ev, unknown = [], []
    seen_func = set()
    seen_state = set()
    q = deque([(start_sid, start_name, 0, "start")])
    while q and len(seen_func) < MAX_FUNCS:
        sid, name, d, via = q.popleft()
        if (sid, name) in seen_state:
            continue
        seen_state.add((sid, name))
        node = node_of.get(sid)
        key = sid_key.get(sid)
        if node is None or key is None:
            continue
        news, binds = [], []
        chg = [] if name == "RET" else changes_value(node, name)
        if d < MAX_HOPS:
            if name == "RET":
                # ---- E2：被调函数的返回值 → 调用方的接收位置
                for caller in sorted(repo.called_by[sid]):
                    if caller not in window_sids:
                        continue
                    cnode = node_of.get(caller)
                    ckey = sid_key.get(caller)
                    if cnode is None or ckey is None:
                        continue
                    for child in ast.walk(cnode):
                        if not isinstance(child, ast.Call):
                            continue
                        tname = dotted(child.func)
                        if not tname:
                            continue
                        if repo.resolve(repo.symbols[caller], tname) != sid:
                            continue
                        use = use_site(cnode, child)
                        if use is None:
                            unknown.append([child.lineno, "call_use_unknown"])
                            continue
                        kind, ln, vname = use
                        binds.append([child.lineno, f"ret->{kind}", list(ckey)])
                        if vname:
                            news.append((caller, vname, d + 1, "ret"))
                        else:
                            unknown.append([child.lineno, f"ret_use_{kind}"])
            else:
                # ---- E1：实参 → 形参
                for child in ast.walk(node):
                    if not isinstance(child, ast.Call):
                        continue
                    args = list(child.args)
                    kws = [k for k in child.keywords if k.arg]
                    hit = None
                    for i, a in enumerate(args):
                        if expr_uses(a, name):
                            hit = ("pos", i)
                            break
                    if hit is None:
                        for k in kws:
                            if expr_uses(k.value, name):
                                hit = ("kw", k.arg)
                                break
                    if hit is None:
                        continue
                    tname = dotted(child.func)
                    if not tname:
                        unknown.append([child.lineno, "call_not_dotted"])
                        continue
                    callee = repo.resolve(repo.symbols[sid], tname)
                    if callee is None:
                        unknown.append([child.lineno, f"callee_unresolved:{tname}"])
                        continue
                    if callee not in window_sids:
                        unknown.append([child.lineno, "callee_out_of_window"])
                        continue
                    cnode = node_of.get(callee)
                    if cnode is None:
                        unknown.append([child.lineno, "callee_no_ast"])
                        continue
                    pos, kw, vararg, kwarg = params_of(cnode)
                    offset = 1 if repo.symbols[callee].kind == "method" else 0
                    if hit[0] == "pos":
                        idx = hit[1] + offset
                        if idx < len(pos):
                            pname = pos[idx]
                        elif vararg:
                            pname = vararg
                        else:
                            unknown.append([child.lineno, "arity_mismatch"])
                            continue
                    else:
                        if hit[1] in kw:
                            pname = hit[1]
                        elif kwarg:
                            pname = kwarg
                        else:
                            unknown.append([child.lineno, "kwarg_unknown"])
                            continue
                    binds.append([child.lineno, f"arg->{pname}", list(sid_key[callee])])
                    news.append((callee, pname, d + 1, "arg"))
                # ---- E3：本地名 ← 被调函数返回值
                for child in ast.walk(node):
                    if isinstance(child, ast.Assign):
                        targets, value = child.targets, child.value
                    elif isinstance(child, ast.AnnAssign) and child.value is not None:
                        targets, value = [child.target], child.value
                    else:
                        continue
                    if not isinstance(value, ast.Call):
                        continue
                    if not any(isinstance(t, ast.Name) and t.id == name for t in targets):
                        continue
                    tname = dotted(value.func)
                    if not tname:
                        unknown.append([child.lineno, "src_not_dotted"])
                        continue
                    callee = repo.resolve(repo.symbols[sid], tname)
                    if callee is None:
                        unknown.append([child.lineno, f"src_unresolved:{tname}"])
                        continue
                    if callee not in window_sids:
                        unknown.append([child.lineno, "src_out_of_window"])
                        continue
                    binds.append([child.lineno, "ret->assign", list(sid_key[callee])])
                    news.append((callee, "RET", d + 1, "src"))
                # ---- E2：本函数把 tracked 名字返回给调用方
                if any(isinstance(x, (ast.Return, ast.Raise))
                       and getattr(x, "value", None) is not None
                       and expr_uses(x.value, name)
                       for x in ast.walk(node)):
                    for caller in sorted(repo.called_by[sid]):
                        if caller not in window_sids:
                            continue
                        cnode = node_of.get(caller)
                        ckey = sid_key.get(caller)
                        if cnode is None or ckey is None:
                            continue
                        for child in ast.walk(cnode):
                            if not isinstance(child, ast.Call):
                                continue
                            tname = dotted(child.func)
                            if not tname:
                                continue
                            if repo.resolve(repo.symbols[caller], tname) != sid:
                                continue
                            use = use_site(cnode, child)
                            if use is None:
                                unknown.append([child.lineno, "call_use_unknown"])
                                continue
                            kind, ln, vname = use
                            binds.append([child.lineno, f"ret->{kind}", list(ckey)])
                            if vname:
                                news.append((caller, vname, d + 1, "ret"))
        lines = node_lines(source_of[key[0]], repo.symbols[sid].start,
                           repo.symbols[sid].end, MAX_LINES)
        ev.append({"key": list(key), "hop": d, "kind": via, "name": name,
                   "change": chg, "binds": binds, "lines": lines,
                   "verified": bool(binds), "unknown": ""})
        seen_func.add(sid)
        for st in news:
            if st[0] not in seen_func:
                q.append(st)
    return ev, unknown


def reach(repo, starts, window_sids, max_depth=6):
    """从起点集合沿普通调用边前向可达的全部函数 → 跳数。用于诊断跳数上限是否是约束。"""
    dist = {}
    q = deque()
    for st in starts:
        dist[st["sid"]] = 0
        q.append(st["sid"])
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= max_depth:
            continue
        for nxt in repo.calls[cur]:
            if nxt in window_sids and nxt not in dist:
                dist[nxt] = d + 1
                q.append(nxt)
    return dist


def use_site(func_node, call):
    """调用结果在调用方的使用位置：(kind, 行号, 承接变量名或 None)。"""
    for child in ast.walk(func_node):
        if isinstance(child, ast.Assign) and child.value is call:
            for t in child.targets:
                if isinstance(t, ast.Name):
                    return ("assign", child.lineno, t.id)
                if isinstance(t, ast.Attribute):
                    return ("assign_attr", child.lineno, t.attr)
            return ("assign_other", child.lineno, None)
        if isinstance(child, ast.AnnAssign) and child.value is call:
            if isinstance(child.target, ast.Name):
                return ("assign", child.lineno, child.target.id)
            return ("assign_other", child.lineno, None)
        if isinstance(child, (ast.Return, ast.Raise)) and getattr(child, "value", None) is call:
            return ("return", child.lineno, None)
        if isinstance(child, ast.Expr) and child.value is call:
            return ("bare", child.lineno, None)
    return None


def arm_b(repo, starts, window_sids, sid_key, node_of, source_of):
    """把多起点的 B 证据合并：同一函数保留跳数最小的一条，并合并其 binds / change。"""
    ev, unknown = [], []
    for st in starts:
        e, u = arm_b_one(repo, st["sid"], st["anchor"], window_sids, sid_key,
                         node_of, source_of)
        ev.extend(e)
        unknown.extend(u)
    merged, seen = [], {}
    for e in sorted(ev, key=lambda x: (x["hop"], x["key"])):
        k = tuple(e["key"])
        if k in seen:
            tgt = merged[seen[k]]
            for b in e["binds"]:
                if b not in tgt["binds"]:
                    tgt["binds"].append(b)
            for c in e["change"]:
                if c not in tgt["change"]:
                    tgt["change"].append(c)
            if e["binds"]:
                tgt["verified"] = True
            seen[k] = seen[k]
            continue
        seen[k] = len(merged)
        merged.append(e)
    for e in merged:
        e["change"].sort()
        e["binds"].sort()
    return merged[:MAX_FUNCS], unknown


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--iids", default="")
    ap.add_argument("--outdir", default="")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(RSS_LIMIT)
    outdir = Path(args.outdir) if args.outdir else RUNS / f"{ts()}-evidence"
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

    print(f"stage=value-flow tasks={len(iids)} hops={MAX_HOPS} funcs={MAX_FUNCS} "
          f"lines={MAX_LINES} anchors={ANCHOR_MAX} model_calls=0", flush=True)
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
                qset = set(terms)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                snap = w.snapshot_id
                allf = w.all_functions()
                fset = set(files)
                ordered = [f for f in allf
                           if f["path"] in fset and not P0._is_test_path(f["path"])]
                ordered.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                a_keys = [(f["path"], f["qname"]) for f in ordered]
                rank = {k: i + 1 for i, k in enumerate(a_keys)}

                repo = Repository(conn, snap, *identity(conn, snap))
                sid_key, node_of, source_of = {}, {}, {}
                trees = {}
                for path in {k[0] for k in a_keys}:
                    text_src = repo.source.get(path)
                    if text_src is None:
                        continue
                    source_of[path] = text_src
                    try:
                        trees[path] = ast.parse(text_src, filename=path)
                    except SyntaxError:
                        continue
                fn_at = defaultdict(dict)
                for path, tree in trees.items():
                    for node in ast.walk(tree):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            fn_at[path][node.lineno] = node
                for key in a_keys:
                    cands = repo.lookup.get(key, [])
                    if len(cands) != 1:
                        continue
                    sid = cands[0]
                    node = fn_at.get(key[0], {}).get(repo.symbols[sid].start)
                    if node is None:
                        continue
                    sid_key[sid] = key
                    node_of[sid] = node
                window_sids = set(sid_key)

                # ---- 锚点：issue 词项 ∩ 窗口标识符，按 df 升序取至多 ANCHOR_MAX
                idents = defaultdict(set)
                for sid, key in sid_key.items():
                    ids = func_identifiers(node_of[sid])
                    for t in qset:
                        if t in ids:
                            idents[t].add(key)
                anchors = sorted(idents, key=lambda t: (len(idents[t]), t))[:ANCHOR_MAX]

                # ---- 起点筛选：唯一绑定锚点 → 该函数里只对应一个调用点 / 观察点
                # 每个满足条件的锚点各自成为一个起点；两臂从同一批起点出发。
                uniq_points = {}
                for t in anchors:
                    if len(idents[t]) != 1:
                        continue
                    key = next(iter(idents[t]))
                    sid = next((s for s, k in sid_key.items() if k == key), None)
                    if sid is None:
                        continue
                    pts = screen_points(node_of[sid], {t})
                    uniq_points[t] = {"key": key, "sid": sid, "points": pts}
                singles = sorted(t for t, v in uniq_points.items()
                                 if len(v["points"]) == 1)
                starts = [{"anchor": t,
                           "sid": uniq_points[t]["sid"],
                           "key": list(uniq_points[t]["key"]),
                           "line": uniq_points[t]["points"][0][0],
                           "kind": uniq_points[t]["points"][0][1]}
                          for t in singles]
                row = {"iid": iid, "n_gold": len(targets), "n_window": len(a_keys),
                       "anchors": anchors,
                       "n_unique_anchor": len(uniq_points),
                       "n_single_point_anchor": len(starts),
                       "bindable": bool(starts),
                       "anchor_points": {t: len(v["points"]) for t, v in uniq_points.items()},
                       "starts": starts[:20],
                       "arms": {}}
                if starts:
                    evA = arm_a(repo, starts, window_sids, sid_key, node_of, source_of)
                    evB, unkB = arm_b(repo, starts, window_sids, sid_key,
                                      node_of, source_of)
                    row["arms"]["A"] = {"n_func": len(evA),
                                        "n_lines": sum(len(e["lines"]) for e in evA),
                                        "evidence": evA[:MAX_FUNCS]}
                    row["arms"]["B"] = {"n_func": len(evB),
                                        "n_lines": sum(len(e["lines"]) for e in evB),
                                        "n_verified": sum(1 for e in evB if e["verified"]),
                                        "n_change": sum(1 for e in evB if e["change"]),
                                        "unknown": unkB[:20],
                                        "evidence": evB[:MAX_FUNCS]}
                    # 计分：只在此时读 gold（起点筛选与两臂取证均未使用）
                    miss127 = {t for t in targets if t in rank and t not in hit127.get(iid, set())}
                    miss_bm25 = {t for t in targets if t in rank and rank[t] > K10}
                    reachd = reach(repo, starts, window_sids)
                    row["gold_in_window"] = sum(1 for t in targets if t in rank)
                    row["miss127"] = [list(t) for t in sorted(miss127)]
                    row["miss_bm25"] = [list(t) for t in sorted(miss_bm25)]
                    # 诊断：漏选目标是否沿普通调用边可达（前向 6 跳，不设函数数上限）
                    reachd = reach(repo, starts, window_sids)
                    sid_of_key = {tuple(k): s for s, k in sid_key.items()}
                    reachable = {t for t in miss127
                                 if t in sid_of_key and sid_of_key[t] in reachd}
                    row["diag"] = {
                        "reach_n": len(reachd),
                        "miss127_reachable": len(reachable),
                        "miss127_reachable_depths": sorted(reachd[sid_of_key[t]]
                                                           for t in reachable),
                        "start_in_hit127": [list(s["key"]) for s in starts
                                            if tuple(s["key"]) in hit127.get(iid, set())],
                        "start_in_miss127": [list(s["key"]) for s in starts
                                             if tuple(s["key"]) in miss127],
                    }
                    for arm in ("A", "B"):
                        cov = {tuple(e["key"]) for e in row["arms"][arm]["evidence"]}
                        if arm == "B":
                            covV = {tuple(e["key"]) for e in row["arms"][arm]["evidence"]
                                    if e["verified"]}
                        else:
                            covV = set()
                        row[f"{arm}_cov"] = [list(k) for k in sorted(cov)]
                        row[f"{arm}_cov_verified"] = [list(k) for k in sorted(covV)]
                        row[f"{arm}_miss127_covered"] = [list(t) for t in sorted(miss127 & cov)]
                        row[f"{arm}_miss127_verified"] = [list(t) for t in sorted(miss127 & covV)]
                        row[f"{arm}_missbm25_covered"] = [list(t) for t in sorted(miss_bm25 & cov)]
                        row[f"{arm}_missbm25_verified"] = [list(t) for t in sorted(miss_bm25 & covV)]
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
    out = {"experiment": EXPERIMENT, "tasks": len(rows), "errors": errors,
           "hops": MAX_HOPS, "funcs": MAX_FUNCS, "lines": MAX_LINES,
           "anchors": ANCHOR_MAX,
           "gold": sum(r["n_gold"] for r in rows),
           "window_gold": sum(r.get("gold_in_window") or 0 for r in rows),
           "screen": {
               "bindable": sum(1 for r in rows if r["bindable"]),
               "no_unique_anchor": sum(1 for r in rows if r["n_unique_anchor"] == 0),
               "no_single_point": sum(1 for r in rows
                                      if r["n_unique_anchor"] and not r["bindable"]),
               "single_point_anchor_median": sorted(r["n_single_point_anchor"]
                                                    for r in rows)[len(rows) // 2],
           }}
    ok = [r for r in rows if r["bindable"]]
    out["cell"] = {}
    for arm in ("A", "B"):
        out["cell"][arm] = {
            "n_func": sum(r["arms"][arm]["n_func"] for r in ok),
            "n_lines": sum(r["arms"][arm]["n_lines"] for r in ok),
            "miss127_covered": sum(len(r[f"{arm}_miss127_covered"]) for r in ok),
            "miss127_verified": sum(len(r[f"{arm}_miss127_verified"]) for r in ok),
            "missbm25_covered": sum(len(r[f"{arm}_missbm25_covered"]) for r in ok),
            "missbm25_verified": sum(len(r[f"{arm}_missbm25_verified"]) for r in ok),
            "tasks_with_miss127": sum(1 for r in ok if r[f"{arm}_miss127_covered"]),
        }
    out["cell"]["B"]["n_verified_func"] = sum(r["arms"]["B"]["n_verified"] for r in ok)
    out["cell"]["B"]["n_change_func"] = sum(r["arms"]["B"]["n_change"] for r in ok)
    out["cell"]["B"]["n_unknown"] = sum(len(r["arms"]["B"]["unknown"]) for r in ok)
    a_only = b_only = both = neither = 0
    for r in ok:
        A = {tuple(x) for x in r["A_miss127_covered"]}
        Bv = {tuple(x) for x in r["B_miss127_verified"]}
        if A and Bv:
            both += 1
        elif Bv:
            b_only += 1
        elif A:
            a_only += 1
        else:
            neither += 1
    out["miss127_targets"] = {"A_only_task": a_only, "B_only_task": b_only,
                              "both_task": both, "neither_task": neither}
    out["diag"] = {
        "miss127_total": sum(len(r.get("miss127") or []) for r in ok),
        "miss127_reachable_6hop": sum(r["diag"]["miss127_reachable"] for r in ok),
        "start_in_miss127_tasks": sum(1 for r in ok if r["diag"]["start_in_miss127"]),
        "start_in_hit127_tasks": sum(1 for r in ok if r["diag"]["start_in_hit127"]),
    }
    # B 的未覆盖 / 新覆盖目标逐条
    out["b_new_targets"] = [{"iid": r["iid"], "key": k}
                            for r in ok for k in r["B_miss127_verified"]
                            if tuple(k) not in {tuple(x) for x in r["A_miss127_covered"]}]
    out["b_lost_targets"] = [{"iid": r["iid"], "key": k}
                             for r in ok for k in r["A_miss127_covered"]
                             if tuple(k) not in {tuple(x) for x in r["B_miss127_verified"]}]
    out["elapsed_s"] = round(time.monotonic() - started, 1)
    out["peak_rss_mb"] = round(peak, 1)
    (outdir / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"done {outdir}")


if __name__ == "__main__":
    main()
