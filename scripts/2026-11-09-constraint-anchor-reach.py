"""零调用探针：约束锚点式候选扩张的可达性上限。

问题
----
在花任何模型调用之前，先测「约束驱动扩张」这一动作的**必要条件**：
它能否把 gold 的可达率从 40.1%（§17.30：M4 起点集 = 前 10 文件 x by_file[:3]，
149/372）抬到 >=60%。若不能，缺口在哪一层、上限是多少。

三条读数，缺一条都不能下结论
--------------------------
P-1 名锚点直取
    从 problem_statement 抽代码标识符（行内代码片段 / 点号路径 / snake_case /
    CamelCase / name( 调用写法 / traceback 帧），做与 p1_access.P1World.by_name
    **完全同构**的匹配（直接调用它）。报 372 gold / 可动 131 / 命中 114 三组的
    命中率，并按 in_file_rank 与两层分桶分层。
P-2 组合可达
    候选 = 前 F 文件内 by_file[:k] U 名锚点 U 类名锚点 U 类内兄弟 U 路径锚点。
    扫 k in {3,5,10,15} x F in {10,15}。**同时报候选集规模与等预算对照**：
      · 无预算上限：候选集能撑多大（这是 headroom，不是可达性改进）
      · 等预算：把并集按固定顺序压到 B 个（B=30/50/100/200/400/800），
        与同预算的均匀随机抽样逐 B 对照
    否则「可达率上升」可能只是「网撒大了」。
P-3 决策可表达性
    在 P-2 集合上统计可动 gold 中有多少能与某条**只来自 issue 文本**的
    可用约束同源（K1 自身名 / K2 类名 / K3 同类兄弟名 / K4 文件路径），
    即能构成「约束 - 候选 - 检查分支」可判定的决策点。只给下界口径。

三条诚实性检验（在报数之前先过）
------------------------------
L1 基线复算    本脚本的 window_only F10_k3 必须精确等于 §17.30 的 149/372。
L2 置换对照    把 A 题的锚点用到同快照的另一题 B 上（donor anchors），
               看 gold 命中率是否塌回随机水平。若 donor 也高，说明锚点没信息量。
L3 等预算对照  见 P-2：同样 B 个候选时，锚点并集 vs 均匀随机。

两个分桶轴，不混用
------------------
轴 1（容量轴，§17.30 三分）：gold 在全仓函数序的全局名次
    R1_10(114) / R11_200 可动(131) / R_out 容量(127)
轴 2（起点可达轴，§17.30 四桶）：前 10 文件 x by_file[:3]
    A_file_not_top10(109) / B_outside_pool(51) / C_not_top3(63) / D_top3(149)
「前 10 文件」取**全仓函数序前 10 个不同文件**（与 M4 实现一致），不取 S0 文件序
——两者在 294 题上全不相同，用 S0 口径会把 D 桶算成 147。

硬约束
------
* data/ 只读；不使用 patch / test_patch / FAIL_TO_PASS；不读其他工作区。
* 锚点只从 issue 文本抽，**不从 gold 反推**。候选集在触到 gold 之前算完。
* 全量 300 题，不抽样（--limit 仅用于冒烟，结果不进结论）。
* 不重写检索底座：复用 pool.Pool / pool.issue_terms 与 p1_access.P1World 的
  by_name / by_file / containment 语义。

缓存自查
--------
pool_cache.jsonl.gz 只作**一致性对照**，不作替代：逐题比对 live Pool.pool(200)
与 cache['pool'] 的 (path, qname, s0_rank, in_file_rank)，不一致逐题落盘。

用法
----
    python scripts/2026-11-09-constraint-anchor-reach.py --workers 6
    python scripts/2026-11-09-constraint-anchor-reach.py --limit 12 --outdir <outdir>
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import statistics as st
import sys
import time
from collections import Counter, defaultdict
from multiprocessing import Pool as MPool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))

CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"

F_GRID = (10, 15)
K_GRID = (3, 5, 10, 15)
BASE_F, BASE_K = 10, 3
BUDGETS = (30, 50, 100, 200, 400, 800)
STREAM_CAP = 1200
BT = chr(96)

RE_BACKTICK = re.compile(BT + r"([^" + BT + r"\n]{1,80})" + BT)
RE_FENCE = re.compile(BT * 3 + r"[a-zA-Z0-9_+-]*\n(.*?)" + BT * 3, re.S)
RE_STACK = re.compile(r'File "([^"]+)", line (\d+), in (\w+)')
RE_PYPATH = re.compile(r"[A-Za-z0-9_./\\-]+\.py\b")
RE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
RE_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
RE_CAMEL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b")
RE_CALL = re.compile(r"\b([A-Za-z_]\w{2,})\s*\(")

STOP_NAMES = set("""
the and for not but with this that from when have has was were are you can
get set run new old another all any some use used using test tests error issue
int str list dict set self none true false return value values name names
type types class object file files line lines code data path args kwargs obj
here there what when why how does did not yet also just only same other
""".split())


def extract_anchors(text):
    """从 issue 文本抽标识符锚点与文件路径锚点。**不看 gold，纯文本规则。**"""
    names, files = {}, set()

    def add(n, src):
        n = (n or "").strip().strip(BT).strip()
        if not n or not RE_IDENT.match(n):
            return
        last = n.split(".")[-1]
        if len(last) < 3 or last.lower() in STOP_NAMES:
            return
        names.setdefault(last, set()).add(src)
        if "." in n:
            names.setdefault(n, set()).add(src + ":dotted")

    for raw in RE_BACKTICK.findall(text):
        t = raw.strip()
        if RE_IDENT.match(t):
            add(t, "backtick")
    for block in RE_FENCE.findall(text):
        for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_.]*", block):
            tok = m.group(0)
            if "." in tok or "_" in tok:
                add(tok, "fence")
    for m in RE_SNAKE.findall(text):
        add(m, "snake")
    for m in RE_CAMEL.findall(text):
        add(m, "camel")
    for m in RE_CALL.findall(text):
        add(m, "call")
    for path, _ln, fn in RE_STACK.findall(text):
        add(fn, "stack")
        files.add(path.replace("\\", "/"))
    for m in RE_PYPATH.findall(text):
        files.add(m.replace("\\", "/"))
    return sorted(names), sorted(files)


def K(p, q):
    return str(p) + "\x00" + str(q)


def load_cache_index():
    idx = {}
    if CACHE.exists():
        with gzip.open(CACHE, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    idx[r["iid"]] = r
    return idx


_CACHE = {}


def worker_init(cache_index):
    _CACHE.clear()
    _CACHE.update(cache_index)


def _resolve(world, anchor_names):
    """一组锚点 -> (名命中, 类命中, 兄弟命中, 路径命中, 已解析锚点数, 名命中数)。

    类命中与兄弟命中都是**从名锚点派生的**：兄弟命中恒建立在名命中之上。
    这一点必须在报告里写明——它不是独立的第二条证据。
    """
    name_hits, cls_hits = set(), set()
    resolving = 0
    for a in anchor_names:
        fs = world.by_name(a)
        if fs:
            resolving += 1
            for f in fs:
                name_hits.add(K(f["path"], f["qname"]))
        n0 = 0
        for eid, u in world.class_of.items():
            q = (u.get("qualified_name") or "").lower()
            n = a.lower()
            if q == n or q.endswith("." + n) or q.endswith("_" + n):
                for s in world.children_of.get(eid, ()):
                    p, qq = s.get("path"), s.get("qualified_name")
                    if world.function(p, qq):
                        cls_hits.add(K(p, qq))
                        n0 += 1
        if n0:
            resolving += 1

    sib_hits = set()
    for k0 in name_hits:
        p, q = k0.split("\x00", 1)
        f = world.function(p, q)
        if not f:
            continue
        for s in world.containment(f)["siblings"]:
            sib_hits.add(K(s.get("path"), s.get("qname")))

    path_hits = set()
    return name_hits, cls_hits, sib_hits, path_hits, resolving


def work(args):
    """单题。候选集在触到 gold 之前算完；gold 只用于事后 join。"""
    iid, gold_targets, anchors, anc_files, donor_anchors = args
    import pool as P
    import p1_access as A

    t0 = time.time()
    w = A.P1World(iid)
    try:
        terms, text = P.issue_terms(iid)
        w.build(terms)
        p0 = w._p0
        fmeta = {(f["path"], f["qname"]): f for f in w.functions}

        # ===================== 候选生成（gold 未被触碰）=====================
        name_hits, cls_hits, sib_hits, _, resolving = _resolve(w, anchors)

        # L2 置换对照：别人的锚点
        d_name, d_cls, d_sib, _, d_resolving = _resolve(w, donor_anchors)

        # 路径锚点
        path_files = []
        for af in anc_files:
            norm = af.lstrip("./")
            cands = [p for p in w.paths
                     if p == norm or p.endswith("/" + norm) or norm.endswith("/" + p)]
            if cands:
                path_files.append(min(cands, key=len))
        path_hits = set()
        for p in path_files:
            for f in w.by_file(p)[:max(K_GRID)]:
                path_hits.add(K(f["path"], f["qname"]))

        # 前 F 个不同文件（全仓函数序，与 M4 一致）
        win, win_files = {}, {}
        for F in F_GRID:
            files, seen = [], set()
            for f in w.functions:
                if f["path"] in seen:
                    continue
                seen.add(f["path"])
                files.append(f["path"])
                if len(files) >= F:
                    break
            win_files[str(F)] = files
            win[str(F)] = [[K(f["path"], f["qname"])
                            for f in w.by_file(p)[:max(K_GRID)]] for p in files]

        # ---- 等预算流（两条顺序，逐条带路由标签）----
        # anchor_first：约束锚点优先，窗口兜底 —— 这才是「约束锚点式扩张」本来的动作
        # window_first：窗口优先，锚点补齐 —— 作为对照，看锚点是否只在捡窗口漏
        groups = [("name", name_hits), ("class", cls_hits),
                  ("sibling", sib_hits), ("path", path_hits),
                  ("window", [k0 for lst in win["15"] for k0 in lst])]

        def build(order):
            seen, out = set(), []
            for tag in order:
                for k0 in sorted(dict(groups)[tag]) if tag != "window" else dict(groups)["window"]:
                    if k0 in seen:
                        continue
                    seen.add(k0)
                    if len(out) >= STREAM_CAP:
                        return out
                    out.append((k0, tag))
            return out

        stream_anchor_first = build(("name", "class", "path", "sibling", "window"))
        stream_window_first = build(("window", "name", "class", "path", "sibling"))
        n_stream = len(stream_anchor_first)

        n_funcs_top15 = sum(len(lst) for lst in win["15"])
        sizes = {"n_funcs": len(w.functions)}
        for F in F_GRID:
            for k in K_GRID:
                c = set()
                for lst in win[str(F)]:
                    c.update(lst[:k])
                sizes["window_F%d_k%d" % (F, k)] = len(c)
        sizes["name_only"] = len(name_hits)
        sizes["class_only"] = len(cls_hits)
        sizes["sibling_only"] = len(sib_hits)
        sizes["path_only"] = len(path_hits)
        sizes["struct_union"] = len(name_hits | cls_hits | sib_hits)
        sizes["full_stream"] = n_stream

        out = {
            "iid": iid, "snapshot_id": w.snapshot_id, "repo": w.repo,
            "n_files": len(w.paths), "n_funcs": len(w.functions),
            "wall_s": round(time.time() - t0, 2),
            "n_anchors": len(anchors), "n_anchors_resolving": resolving,
            "n_name_hits": len(name_hits), "n_cls_hits": len(cls_hits),
            "n_sib_hits": len(sib_hits), "n_path_files": len(path_files),
            "anchors": anchors[:60],
            "name_hits": sorted(name_hits), "cls_hits": sorted(cls_hits),
            "sib_hits": sorted(sib_hits), "path_hits": sorted(path_hits),
            "donor_name_hits": sorted(d_name), "donor_cls_hits": sorted(d_cls),
            "donor_sib_hits": sorted(d_sib),
            "n_donor_anchors": len(donor_anchors),
            "n_donor_resolving": d_resolving,
            "win": win, "win_files": win_files, "sizes": sizes,
            "n_funcs_top15_files": n_funcs_top15,
            "stream_anchor_first": stream_anchor_first,
            "stream_window_first": stream_window_first,
        }

        # ===================== gold 在此处才被读入 =====================
        top_files = set(win_files["10"])
        top_files15 = set(win_files["15"])
        rows = []
        for (p, q) in gold_targets:
            f = fmeta.get((p, q))
            k0 = K(p, q)
            grank = f["s0_rank"] if f else None
            ifr = f["in_file_rank"] if f else None
            rows.append({
                "iid": iid, "path": p, "qname": q,
                "global_rank": grank, "in_file_rank": ifr,
                "file_in_top10_files": p in top_files,
                "file_in_top15_files": p in top_files15,
                "cap_bucket": ("R_out" if grank is None or grank > 200 else
                               ("R1_10" if grank <= 10 else "R11_200")),
                "s0_bucket": ("A_file_not_top10" if p not in top_files else
                              ("B_outside_pool" if grank is None or grank > 200 else
                               ("D_top3" if (ifr or 99) <= 3 else "C_not_top3"))),
                "hit_by_name": k0 in name_hits,
                "hit_by_class": k0 in cls_hits,
                "hit_by_sibling": k0 in sib_hits,
                "hit_by_path": k0 in path_hits,
                "hit_by_donor_name": k0 in d_name,
                "hit_by_donor_cls": k0 in d_cls,
                "hit_by_donor_any": (k0 in d_name or k0 in d_cls or k0 in d_sib),
            })
        out["gold_rows"] = rows

        rec = _CACHE.get(iid)
        if rec is None:
            out["cache_ok"] = False
            out["cache_bad"] = ["no_cache_entry"]
        else:
            live, cached = p0.pool(200), rec["pool"]
            bad = []
            if len(live) != len(cached):
                bad.append("len %d != %d" % (len(live), len(cached)))
            for x, y in zip(live, cached):
                if (x["path"] != y["path"] or x["qname"] != y["qname"]
                        or x["s0_rank"] != y["s0_rank"]
                        or x["in_file_rank"] != y["in_file_rank"]):
                    bad.append("%s|%s" % (x["path"], x["qname"]))
                    if len(bad) >= 5:
                        break
            out["cache_ok"] = not bad
            out["cache_bad"] = bad
        return out
    finally:
        w.close()


def rate(n, d):
    return round(n / d, 4) if d else None


def cand(r, F, k, use_struct=True, use_path=False):
    c = set()
    for lst in r["win"][str(F)]:
        c.update(lst[:k])
    if use_struct:
        c |= set(r["name_hits"]) | set(r["cls_hits"]) | set(r["sib_hits"])
    if use_path:
        c |= set(r["path_hits"])
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outdir", default="")
    ap.add_argument("--no-donor", action="store_true")
    ap.add_argument("--resume", action="store_true",
                    help="复用 outdir/raw_tasks.jsonl，跳过建索引阶段")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    import pool as P
    import evaluate as E

    gold = E.load_gold(P.lite_ids())
    gold_fn = {k: v for k, v in gold.items() if v["targets"]}
    iids = sorted(gold_fn)
    if a.limit:
        iids = iids[:a.limit]

    out = Path(a.outdir) if a.outdir else ROOT / (
        "runs/early-probes/009-mechanism-library/%s-constraint-reach" % time.strftime("%Y%m%dT%H%M"))
    out.mkdir(parents=True, exist_ok=True)

    # ---- 阶段 A：只读文本，抽锚点（快，父进程）----
    texts, anchors, anc_files = {}, {}, {}
    with (ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl").open(
            encoding="utf-8") as f:
        want = set(iids)
        for line in f:
            d = json.loads(line)
            if d["instance_id"] in want:
                texts[d["instance_id"]] = d.get("problem_statement") or ""
    for iid in iids:
        nm, fl = extract_anchors(texts.get(iid, ""))
        anchors[iid] = nm
        anc_files[iid] = fl

    # ---- donor 分配：同快照优先（同 repo 同 commit），否则同 repo，否则全局 ----
    by_snap, by_repo = defaultdict(list), defaultdict(list)
    for iid in iids:
        by_repo[iid.split("-")[0]].append(iid)
    donors = {}
    rng = 20261109
    for n, iid in enumerate(iids):
        pool_ = [x for x in by_repo[iid.split("-")[0]] if x != iid]
        if not pool_:
            pool_ = [x for x in iids if x != iid]
        donors[iid] = pool_[(n * 37 + 11) % len(pool_)] if pool_ else iid
    print("题数 %d；donor 覆盖 %d" % (len(iids), len(set(donors.values()))), flush=True)

    cache_index = load_cache_index()
    print("缓存索引 %d 题；输出 %s" % (len(cache_index), out), flush=True)

    t0 = time.time()
    recs = []
    raw_path = out / "raw_tasks.jsonl"
    if a.resume and raw_path.exists():
        recs = [json.loads(l) for l in raw_path.read_text(encoding="utf-8").splitlines()
                if l.strip()]
        print("复用 raw_tasks.jsonl：%d 题（跳过建索引）" % len(recs), flush=True)
    else:
        jobs = [(i, [tuple(x) for x in gold_fn[i]["targets"]], anchors[i],
                 anc_files[i], [] if a.no_donor else anchors[donors[i]]) for i in iids]
        with MPool(a.workers, initializer=worker_init, initargs=(cache_index,)) as mp:
            for n, r in enumerate(mp.imap_unordered(work, jobs), 1):
                recs.append(r)
                if n % 20 == 0 or n == len(iids):
                    print("  %d/%d  %.0fs" % (n, len(iids), time.time() - t0), flush=True)
    recs.sort(key=lambda r: r["iid"])
    for r in recs:
        r["donor_iid"] = donors[r["iid"]]
    # 原始逐题结果先落盘：后续汇总若出 bug，不必重跑 300 题建索引（~4 min）
    if not (a.resume and raw_path.exists()):
        with raw_path.open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("原始逐题结果已落盘 %s" % raw_path, flush=True)

    per_gold = [g for r in recs for g in r["gold_rows"]]
    n_gold = len(per_gold)
    summ = {"meta": {
        "n_tasks": len(recs), "n_gold": n_gold,
        "n_tasks_lite": len(gold), "n_tasks_func_level": len(gold_fn),
        "grid": {"F": list(F_GRID), "k": list(K_GRID)},
        "base": {"F": BASE_F, "k": BASE_K}, "budgets": list(BUDGETS),
        "wall_s": round(time.time() - t0, 1), "workers": a.workers,
        "limit": a.limit,
        "note_limit": ("limit>0 为冒烟，读数不进结论" if a.limit else "全量"),
    }}

    # ---------------- 缓存自查 ----------------
    summ["cache_check"] = {
        "n_ok": sum(1 for r in recs if r.get("cache_ok")),
        "n_bad": sum(1 for r in recs if not r.get("cache_ok")),
        "bad": [(r["iid"], r.get("cache_bad")) for r in recs
                if not r.get("cache_ok")][:10],
    }
    summ["anchor_stats"] = {
        "mean_anchors_per_task": round(st.mean(r["n_anchors"] for r in recs), 2),
        "median_anchors_per_task": st.median([r["n_anchors"] for r in recs]),
        "mean_resolving_per_task": round(
            st.mean(r["n_anchors_resolving"] for r in recs), 2),
        "mean_name_hits_per_task": round(
            st.mean(len(r["name_hits"]) for r in recs), 2),
        "median_name_hits_per_task": st.median([len(r["name_hits"]) for r in recs]),
        "mean_cls_hits_per_task": round(st.mean(len(r["cls_hits"]) for r in recs), 2),
        "mean_sib_hits_per_task": round(st.mean(len(r["sib_hits"]) for r in recs), 2),
        "tasks_with_no_name_hit": sum(1 for r in recs if not r["name_hits"]),
        "tasks_with_no_cls_hit": sum(1 for r in recs if not r["cls_hits"]),
    }

    # ---------------- P-1 ----------------
    def sub(pred):
        s = [g for g in per_gold if pred(g)]
        n = len(s)

        def c(tag):
            return sum(1 for g in s if g[tag])
        return {"n": n, "name": c("hit_by_name"), "name_rate": rate(c("hit_by_name"), n),
                "cls": c("hit_by_class"), "cls_rate": rate(c("hit_by_class"), n),
                "sib": c("hit_by_sibling"), "sib_rate": rate(c("hit_by_sibling"), n),
                "path": c("hit_by_path"), "path_rate": rate(c("hit_by_path"), n),
                "struct_any": c("hit_by_name") + 0,
                "struct_any_n": sum(1 for g in s if g["hit_by_name"]
                                    or g["hit_by_class"] or g["hit_by_sibling"]),
                "struct_any_rate": rate(sum(1 for g in s if g["hit_by_name"]
                                            or g["hit_by_class"] or g["hit_by_sibling"]), n)}

    p1 = {"all": sub(lambda g: True)}
    p1["by_cap_bucket"] = {
        "R1_10_hit": sub(lambda g: g["cap_bucket"] == "R1_10"),
        "R11_200_movable": sub(lambda g: g["cap_bucket"] == "R11_200"),
        "R_out_capacity": sub(lambda g: g["cap_bucket"] == "R_out"),
    }
    p1["by_s0_bucket"] = {b: sub(lambda g, b=b: g["s0_bucket"] == b)
                          for b in ("A_file_not_top10", "B_outside_pool",
                                    "C_not_top3", "D_top3")}
    p1["by_in_file_rank"] = [dict(
        {"band": "%d-%s" % (lo, "inf" if hi > 10 ** 8 else hi)},
        **sub(lambda g, lo=lo, hi=hi: g["in_file_rank"] is not None
              and lo <= g["in_file_rank"] <= hi)) for lo, hi in
        [(1, 3), (4, 5), (6, 10), (11, 20), (21, 10 ** 9)]]
    summ["P1_name_anchor"] = p1

    # ---------------- L2 置换对照 ----------------
    d_any = sum(1 for g in per_gold if g["hit_by_donor_any"])
    d_name = sum(1 for g in per_gold if g["hit_by_donor_name"])
    summ["L2_donor_placebo"] = {
        "gold_hit_own_anchors_name": sum(1 for g in per_gold if g["hit_by_name"]),
        "gold_hit_own_anchors_struct": sum(
            1 for g in per_gold if g["hit_by_name"] or g["hit_by_class"]
            or g["hit_by_sibling"]),
        "gold_hit_donor_anchors_name": d_name,
        "gold_hit_donor_anchors_struct": d_any,
        "rate_own_name": rate(sum(1 for g in per_gold if g["hit_by_name"]), n_gold),
        "rate_donor_name": rate(d_name, n_gold),
        "rate_own_struct": rate(sum(1 for g in per_gold
                                    if g["hit_by_name"] or g["hit_by_class"]
                                    or g["hit_by_sibling"]), n_gold),
        "rate_donor_struct": rate(d_any, n_gold),
        "mean_donor_anchors": round(st.mean(r["n_donor_anchors"] for r in recs), 2),
    }

    # ---------------- P-2 网格 ----------------
    def eval_grid(F, k, use_struct, use_path):
        tg = tt = ta = tc = 0
        exp = 0.0
        for r in recs:
            c = cand(r, F, k, use_struct, use_path)
            tc += len(c)
            exp += len(r["gold_rows"]) * len(c) / max(1, r["n_funcs"])
            n = sum(1 for g in r["gold_rows"] if K(g["path"], g["qname"]) in c)
            tg += n
            tt += len(r["gold_rows"])
            ta += 1 if n else 0
        return {"gold_hit": tg, "gold_total": tt, "gold_rate": rate(tg, tt),
                "task_any": ta, "task_total": len(recs),
                "task_rate": rate(ta, len(recs)),
                "cand_mean": round(tc / max(1, len(recs)), 1),
                "expected_if_uniform_random": round(exp, 2)}

    grid = {"F%d_k%d" % (F, k): {
        "window_only": eval_grid(F, k, False, False),
        "with_struct": eval_grid(F, k, True, False),
        "with_struct_path": eval_grid(F, k, True, True)}
        for F in F_GRID for k in K_GRID}
    summ["P2_grid"] = grid

    b = grid["F10_k3"]["window_only"]
    summ["L1_baseline_check"] = {
        "expected_gold_hit": 149, "expected_rate": round(149 / 372, 4),
        "got_gold_hit": b["gold_hit"], "got_rate": b["gold_rate"],
        "match": b["gold_hit"] == 149,
        "note": "F10_k3 window_only 必须精确等于 §17.30 起点可达 149/372",
    }

    # 每路独立规模与独立命中（只在这一路单独出现时）
    def decomp(F, k):
        d = Counter()
        for r in recs:
            win = set()
            for lst in r["win"][str(F)]:
                win.update(lst[:k])
            nh, ch = set(r["name_hits"]), set(r["cls_hits"])
            sh, ph = set(r["sib_hits"]), set(r["path_hits"])
            for g in r["gold_rows"]:
                k0 = K(g["path"], g["qname"])
                if k0 in win:
                    d["window"] += 1
                    continue
                hit = []
                if k0 in nh:
                    hit.append("name")
                if k0 in ch:
                    hit.append("class")
                if k0 in sh:
                    hit.append("sibling")
                if k0 in ph:
                    hit.append("path")
                if not hit:
                    d["miss"] += 1
                elif len(hit) == 1:
                    d["unique_" + hit[0]] += 1
                else:
                    d["overlap_%s" % "+".join(hit)] += 1
        return dict(d)

    summ["P2_decompose"] = {"F10_k3": decomp(10, 3), "F15_k15": decomp(15, 15),
                            "F10_k15": decomp(10, 15)}

    # 单路独立可达（该路单独,不考虑窗口与其它路）
    alone = {}
    for tag, tag2 in (("name", "hit_by_name"), ("class", "hit_by_class"),
                      ("sibling", "hit_by_sibling"), ("path", "hit_by_path")):
        n = sum(1 for g in per_gold if g[tag2])
        alone[tag] = {"gold_hit": n, "gold_rate": rate(n, n_gold),
                      "cand_mean": round(st.mean(
                          len(r["%s_hits" % ("path" if tag == "path"
                                             else "name" if tag == "name"
                                             else "cls" if tag == "class"
                                             else "sib")]) for r in recs), 1)}
    summ["P2_paths_alone"] = alone

    # 候选规模
    size_stats = {}
    for key in ("window_F10_k3", "window_F10_k15", "window_F15_k15", "name_only",
                "class_only", "sibling_only", "path_only", "struct_union",
                "full_stream"):
        vals = [r["sizes"][key] for r in recs]
        size_stats[key] = {"mean": round(st.mean(vals), 1),
                           "median": st.median(vals), "max": max(vals)}
    summ["P2_candidate_size"] = size_stats

    # ---------------- 等预算曲线（这是本探针的核心读数）----------------
    # 三条曲线在**同一候选预算 B** 上比较，才说明「锚点式扩张」是否真的更好：
    #   window_only  纯窗口、不含任何锚点（基线）
    #   anchor_first 锚点优先、窗口兜底（约束锚点式扩张本来的动作）
    #   window_first 窗口优先、锚点补齐（对照：锚点是否只在捡窗口的漏）
    # 另给「均匀随机抽 B 个」的解析期望，用来判断前两条是否只在把网撒大。
    def curve_of(field):
        res = {}
        for B in BUDGETS:
            tg = tt = ta = 0
            exp = 0.0
            n_starved = 0
            for r in recs:
                if field == "window_only":
                    ss, cnt = set(), 0
                    for lst in r["win"]["15"]:
                        for k0 in lst:
                            if cnt >= B:
                                break
                            if k0 not in ss:
                                ss.add(k0)
                                cnt += 1
                        if cnt >= B:
                            break
                    if len(ss) < B:
                        n_starved += 1
                else:
                    ss = {x[0] for x in r[field][:B]}
                    if len(ss) < B:
                        n_starved += 1
                n = sum(1 for g in r["gold_rows"] if K(g["path"], g["qname"]) in ss)
                tg += n
                tt += len(r["gold_rows"])
                ta += 1 if n else 0
                exp += len(r["gold_rows"]) * min(len(ss), r["n_funcs"]) / max(1, r["n_funcs"])
            res[str(B)] = {
                "gold_hit": tg, "gold_rate": rate(tg, tt),
                "task_any": ta, "task_rate": rate(ta, len(recs)),
                "expected_if_uniform_random": round(exp, 1),
                "n_tasks_stream_shorter_than_B": n_starved,
            }
        return res

    # 单路等预算曲线：把「哪一路在抬」与「抬它需要多大集合」分开
    per_path_curve = {}
    FIELD = {"name": "name_hits", "class": "cls_hits",
             "sibling": "sib_hits", "path": "path_hits"}
    for tag in ("name", "class", "sibling", "path"):
        field = FIELD[tag]
        res = {}
        for B in BUDGETS:
            tg = tt = ta = tot_c = 0
            for r in recs:
                ss = set(sorted(r[field])[:B])
                tot_c += len(set(r[field]))
                n = sum(1 for g in r["gold_rows"] if K(g["path"], g["qname"]) in ss)
                tg += n
                tt += len(r["gold_rows"])
                ta += 1 if n else 0
            res[str(B)] = {"gold_hit": tg, "gold_rate": rate(tg, tt),
                           "task_any": ta, "task_rate": rate(ta, len(recs)),
                           "mean_available": round(tot_c / max(1, len(recs)), 1)}
        per_path_curve[tag] = res
    summ["P2_budget_curve_per_path"] = per_path_curve

    summ["P2_budget_curve"] = {
        "window_only": curve_of("window_only"),
        "anchor_first": curve_of("stream_anchor_first"),
        "window_first": curve_of("stream_window_first"),
        "comparison_budget": list(BUDGETS),
        "baseline_reference": {"B": 30, "gold_hit": 149,
                               "note": "§17.30 的 40.1% 就是 B=30（10 文件 x 3）"},
    }

    # ---------------- 无 k 上限的文件层上限（k = 该文件全部函数）----------------
    # §17.30 的 57.0% 上界是在**池口径**（只数 U_200 内函数）下算的；
    # P1 的 by_file 返回文件内全部函数，故池外那些 gold 在这一层是可达的。
    unb = {}
    for F, fld in ((10, "file_in_top10_files"), (15, "file_in_top15_files")):
        n = sum(1 for g in per_gold if g[fld])
        unb["F%d_k_inf" % F] = {
            "gold_hit": n, "gold_rate": rate(n, n_gold),
            "task_any": len({g["iid"] for g in per_gold if g[fld]}),
            "cand_mean": round(st.mean(r["n_funcs_top15_files"] for r in recs), 1)
            if F == 15 else None,
            "note": "该层只看「gold 的文件是否在前 F 个文件内」，文件内取全部函数",
        }
    # 再叠加锚点：文件层 + 任何一路锚点
    n_any = sum(1 for g in per_gold if g["file_in_top15_files"] or g["hit_by_name"]
                or g["hit_by_class"] or g["hit_by_sibling"] or g["hit_by_path"])
    unb["F15_k_inf_plus_anchors"] = {"gold_hit": n_any, "gold_rate": rate(n_any, n_gold),
                                     "task_any": len({g["iid"] for g in per_gold
                                                      if g["file_in_top15_files"] or g["hit_by_name"]
                                                      or g["hit_by_class"] or g["hit_by_sibling"]
                                                      or g["hit_by_path"]})}
    summ["P2_file_layer_ceiling"] = unb

    # 分桶可达（缺口在哪一层）
    def bucket_reach(tag_list):
        rows = {}
        for b2 in ("A_file_not_top10", "B_outside_pool", "C_not_top3", "D_top3",
                   "R1_10", "R11_200", "R_out"):
            field = "s0_bucket" if b2[0] in "ABCD" else "cap_bucket"
            rows[b2] = {"n": sum(1 for g in per_gold if g[field] == b2)}
            for tag, kw in tag_list:
                c = 0
                for r in recs:
                    cc = cand(r, *kw)
                    c += sum(1 for g in r["gold_rows"]
                             if g[field] == b2 and K(g["path"], g["qname"]) in cc)
                rows[b2][tag] = c
        return rows

    summ["P2_by_bucket"] = bucket_reach([
        ("base_F10_k3", (10, 3, False, False)),
        ("plus_struct_F10_k3", (10, 3, True, False)),
        ("best_F15_k15", (15, 15, True, False)),
        ("best_plus_path_F15_k15", (15, 15, True, True)),
    ])

    # ---------------- P-3 ----------------
    best_tag = max(grid, key=lambda t: (grid[t]["with_struct_path"]["gold_rate"] or 0,
                                        grid[t]["with_struct_path"]["task_rate"] or 0))
    best_F = int(best_tag[1:].split("_k")[0])
    best_k = int(best_tag.split("_k")[1])
    mrows = []
    for r in recs:
        c = cand(r, best_F, best_k, True, True)
        for g in r["gold_rows"]:
            if K(g["path"], g["qname"]) not in c:
                continue
            layers = []
            if g["hit_by_name"]:
                layers.append("K1_self_name")
            if g["hit_by_class"]:
                layers.append("K2_class_name")
            if g["hit_by_sibling"]:
                layers.append("K3_sibling_name")
            if g["hit_by_path"]:
                layers.append("K4_file_path")
            mrows.append({"iid": r["iid"], "path": g["path"], "qname": g["qname"],
                          "cap_bucket": g["cap_bucket"], "s0_bucket": g["s0_bucket"],
                          "in_file_rank": g["in_file_rank"],
                          "expressible": bool(layers), "layers": layers})

    def p3(pred):
        s = [m for m in mrows if pred(m)]
        ne = sum(1 for m in s if m["expressible"])
        return {"n_reachable": len(s), "n_expressible": ne, "rate": rate(ne, len(s))}

    summ["P3_expressible"] = {
        "grid": {"F": best_F, "k": best_k},
        "all_reachable": p3(lambda m: True),
        "movable_R11_200": p3(lambda m: m["cap_bucket"] == "R11_200"),
        "s0_C_not_top3": p3(lambda m: m["s0_bucket"] == "C_not_top3"),
        "s0_A_file_not_top10": p3(lambda m: m["s0_bucket"] == "A_file_not_top10"),
        "s0_B_outside_pool": p3(lambda m: m["s0_bucket"] == "B_outside_pool"),
        "by_layer": dict(Counter(x for m in mrows for x in m["layers"])),
    }

    # ---------------- 落盘 ----------------
    def dump(name, obj):
        (out / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                encoding="utf-8")

    with (out / "per_task.jsonl").open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps({k: v for k, v in r.items()
                                if k not in ("win", "win_files",
                                             "stream_anchor_first",
                                             "stream_window_first")},
                               ensure_ascii=False) + "\n")
    with (out / "per_gold.jsonl").open("w", encoding="utf-8") as f:
        for g in per_gold:
            f.write(json.dumps(g, ensure_ascii=False) + "\n")
    with (out / "p3_expressible.jsonl").open("w", encoding="utf-8") as f:
        for g in mrows:
            f.write(json.dumps(g, ensure_ascii=False) + "\n")
    dump("summary.json", summ)
    print(json.dumps(summ, ensure_ascii=False, indent=2))
    print("\n输出 %s  总耗时 %.0fs" % (out, time.time() - t0))


if __name__ == "__main__":
    main()
