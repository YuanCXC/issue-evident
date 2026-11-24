"""M-A 前置必要性探针：从 issue 触发入口出发，静态调用链 1~3 跳能到达多少真实修改函数。

零模型调用，只读 data/ 与 runs/。

四项读数（对应用户给的检验表）
1. 入口可提取率      —— 多少题能从 problem_statement 抽出触发入口（规则见下，不用模型）
2. 1~3 跳目标覆盖    —— 从入口出发，多少 gold 函数在 k 跳内可达
3. 搜索空间规模      —— 达成的同时平均/中位要检查多少个函数
4. 同预算对照        —— 相同函数预算下，文件优先枚举能覆盖多少 gold

两个分母都报：
  A 分母 = 有可靠触发入口的题（衡量方法在适用任务上的能力）
  B 分母 = 全部可测题（衡量对 Lite 300 的实际覆盖）

调用边是**按名字的近似**：`self.foo()` / `m.foo()` / `foo()` 一律记作对名为 foo 的
所有函数的边。这会**高估**可达性，因此本探针的数字是**上界**。
"""
import ast, gzip, json, re, sqlite3, statistics as st, sys, time, warnings
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = f"file:{ROOT / 'data/原始数据/repository_runtime_benchmark.sqlite3'}?mode=ro&immutable=1"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
TEST = ROOT / "data/原始数据/SWE-bench/jsonl/test.jsonl"
OUT = ROOT / 'runs/early-probes/007-预研/20261109T1403-ma-reach'
OUT.mkdir(parents=True, exist_ok=True)
warnings.filterwarnings("ignore", category=SyntaxWarning)

HOPS = (1, 2, 3)

# ---------------- 触发入口抽取（确定性规则，无模型） ----------------
RE_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\w+)')
RE_PY_PATH = re.compile(r'[\w./\\-]+\.py\b')
RE_BACKTICK = re.compile(r'`([^`\n]{1,80})`')
RE_CALLPAT = re.compile(r'\b([A-Za-z_]\w{2,})\s*\(')


def extract_entries(text):
    """返回 (文件集合, 符号名集合, 命中来源集合)。"""
    files, syms, src = set(), set(), set()

    for path, _ln, fn in RE_FRAME.findall(text):
        src.add("stacktrace")
        files.add(path.replace("\\", "/"))
        syms.add(fn)

    for m in RE_PY_PATH.findall(text):
        src.add("path")
        files.add(m.replace("\\", "/"))

    for raw in RE_BACKTICK.findall(text):
        tok = raw.strip()
        if not tok:
            continue
        # 纯标识符或点号路径
        if re.fullmatch(r'[A-Za-z_][\w.]*', tok):
            src.add("backtick")
            syms.add(tok.split(".")[-1])
        elif tok.endswith(".py"):
            src.add("backtick")
            files.add(tok.replace("\\", "/"))

    for name in RE_CALLPAT.findall(text):
        src.add("callpat")
        syms.add(name)

    # 去掉过于通用的词，避免入口集合爆炸（这是规则的一部分，先写死）
    syms = {s for s in syms if len(s) >= 3 and s not in STOP}
    return files, syms, src


STOP = {
    "the", "and", "for", "not", "but", "with", "this", "that", "from", "when",
    "have", "has", "was", "were", "are", "you", "can", "get", "set", "run",
    "print", "str", "int", "list", "dict", "len", "self", "none", "true", "false",
    "error", "issue", "test", "call", "value", "name", "type", "object", "class",
}
# 注意：以上只出现在 issue 文本的词（不是代码），语义上等价于「忽略填充词」。


def last_seg(q):
    return (q or "").split(".")[-1]


# ---------------- 快照加载 ----------------
def load_snapshot(sid):
    con = sqlite3.connect(DB, uri=True)
    files = con.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m JOIN file_versions f "
        "ON f.file_version_id=m.file_version_id WHERE m.snapshot_id=? AND m.path LIKE '%.py'",
        (sid,)).fetchall()
    units = con.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m JOIN evidence_units e "
        "ON e.file_version_id=m.file_version_id WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')", (sid,)).fetchall()
    con.close()

    content = {}
    for p, pj in files:
        try:
            d = json.loads(pj)
        except Exception:
            continue
        c = d.get("content") or ""
        if c:
            content[p] = c

    funcs = []            # [{path,qname,start,end}]
    for p, pj in units:
        try:
            u = json.loads(pj)
        except Exception:
            continue
        s, e = u.get("start_line"), u.get("end_line")
        if not s or not e:
            continue
        funcs.append({"path": p, "qname": u.get("qualified_name") or u.get("symbol") or "",
                      "start": s, "end": e})
    return content, funcs


def call_name(node):
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def build_graph(content, funcs):
    """返回 (邻接表 idx->set(idx), 每函数调用名集合)。按名字近似解析。"""
    n = len(funcs)
    by_name = defaultdict(set)
    for i, f in enumerate(funcs):
        by_name[last_seg(f["qname"])].add(i)
        parts = (f["qname"] or "").split(".")
        if len(parts) >= 2:               # 方法：也接受 Class.method
            by_name[parts[-2]].add(i)     # 便于把构造调用接到类上（不精确）

    calls_of = defaultdict(set)
    by_path = defaultdict(list)
    for i, f in enumerate(funcs):
        by_path[f["path"]].append(i)

    for path, idxs in by_path.items():
        src = content.get(path)
        if not src:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            try:
                tree = ast.parse(src.replace("\t", "    "))
            except SyntaxError:
                continue
        owner_of = {}
        for i in idxs:
            for ln in range(funcs[i]["start"], funcs[i]["end"] + 1):
                prev = owner_of.get(ln)
                if prev is None or funcs[prev]["start"] < funcs[i]["start"]:
                    owner_of[ln] = i
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            nm = call_name(node)
            if not nm:
                continue
            o = owner_of.get(getattr(node, "lineno", 0))
            if o is not None:
                calls_of[o].add(nm)

    adj = defaultdict(set)
    for i, names in calls_of.items():
        for nm in names:
            for j in by_name.get(nm, ()):
                if j != i:
                    adj[i].add(j)
    return adj, calls_of


def bfs(adj, starts, max_hop):
    """返回 {func_idx: 最短跳数}。"""
    dist = {}
    frontier = set()
    for s in starts:
        if s not in dist:
            dist[s] = 0
            frontier.add(s)
    for h in range(1, max_hop + 1):
        nxt = set()
        for u in frontier:
            for v in adj.get(u, ()):
                if v not in dist:
                    dist[v] = h
                    nxt.add(v)
        frontier = nxt
        if not frontier:
            break
    return dist


def file_first_cover(s0_paths, funcs, budget):
    """文件优先枚举：按 S0 文件序，把文件内所有函数依次加入，直到达到 budget。"""
    by_path = defaultdict(list)
    for i, f in enumerate(funcs):
        by_path[f["path"]].append(i)
    picked = set()
    for p in s0_paths:
        if len(picked) >= budget:
            break
        for i in by_path.get(p, ()):
            if len(picked) >= budget:
                break
            picked.add(i)
    return picked


def main():
    gold = {}
    for line in XC.open(encoding="utf-8"):
        r = json.loads(line)
        gold[r["iid"]] = r["per_gf"]

    pools = {}
    with gzip.open(PC, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            pools[d["iid"]] = d

    text = {}
    with TEST.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["instance_id"] in gold:
                text[d["instance_id"]] = d.get("problem_statement") or ""

    # 按快照分组
    by_sid = defaultdict(list)
    for iid in gold:
        p = pools.get(iid)
        if p and iid in text:
            by_sid[p["snapshot_id"]].append(iid)

    print(f"可测题 {len(gold)}，覆盖 {len(by_sid)} 个快照", flush=True)

    records = []
    t0 = time.time()
    for k, (sid, iids) in enumerate(sorted(by_sid.items()), 1):
        content, funcs = load_snapshot(sid)
        if not funcs:
            continue
        adj, _ = build_graph(content, funcs)
        pos = {}
        for i, f in enumerate(funcs):
            pos[(f["path"], last_seg(f["qname"]))] = i
        qn_idx = defaultdict(list)
        for i, f in enumerate(funcs):
            qn_idx[last_seg(f["qname"])].append(i)
        path_funcs = defaultdict(list)
        for i, f in enumerate(funcs):
            path_funcs[f["path"]].append(i)

        for iid in iids:
            p = pools[iid]
            gfs = gold[iid]
            efiles, esyms, esrc = extract_entries(text[iid])

            entry = set()
            for s in esyms:
                entry.update(qn_idx.get(s, ()))
            for fp in efiles:
                norm = fp.lstrip("./")
                for path, idxs in path_funcs.items():
                    if path == norm or path.endswith("/" + norm):
                        entry.update(idxs)

            gold_idx = set()
            for g in gfs:
                for i in qn_idx.get(last_seg(g["q"]), ()):
                    if funcs[i]["path"] == g["p"]:
                        gold_idx.add(i)

            rec = {
                "iid": iid, "sid": sid, "n_funcs": len(funcs),
                "n_gold": len(gfs), "gold_mapped": len(gold_idx),
                "has_entry": bool(entry), "entry_src": sorted(esrc),
                "entry_size": len(entry),
            }
            if entry:
                dist = bfs(adj, entry, max(HOPS))
                for h in HOPS:
                    vis = {i for i, d in dist.items() if d <= h}
                    rec[f"space@{h}"] = len(vis)
                    rec[f"gold@{h}"] = len(gold_idx & vis)
                    # 同预算对照：文件优先枚举
                    ff = file_first_cover(p["s0_paths"], funcs, max(1, len(vis)))
                    rec[f"ff_space@{h}"] = len(ff)
                    rec[f"ff_gold@{h}"] = len(gold_idx & ff)
            records.append(rec)
        print(f"  [{k}/{len(by_sid)}] {sid[:22]} funcs={len(funcs)} 累计 {len(records)} 题 "
              f"({time.time()-t0:.0f}s)", flush=True)

    with (OUT / "probe_records.jsonl").open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ---------------- 汇总 ----------------
    tot = len(records)
    with_e = [r for r in records if r["has_entry"]]
    multi = [r for r in records if r["n_gold"] >= 2]

    print("\n===== 1. 入口可提取率 =====")
    print(f"有触发入口 {len(with_e)}/{tot} = {len(with_e)/tot:.1%}")
    srcs = Counter(s for r in with_e for s in r["entry_src"])
    print("来源计数", dict(srcs))
    print(f"入口函数数 中位 {st.median(r['entry_size'] for r in with_e):.0f}"
          if with_e else "n/a")
    me = [r for r in multi if r["has_entry"]]
    print(f"多函数题 {len(me)}/{len(multi)} 有入口 = {len(me)/max(1,len(multi)):.1%}")

    print("\n===== 2/3. 跳数覆盖与搜索空间（分母 A：有入口的题）=====")
    print(f"{'跳':>2} {'gold召回':>10} {'题目全覆盖':>10} {'空间中位':>9} {'空间均值':>9} "
          f"{'FF召回':>8} {'FF全覆盖':>9}")
    for h in HOPS:
        g = sum(r[f"gold@{h}"] for r in with_e)
        gt = sum(r["gold_mapped"] for r in with_e)
        full = sum(1 for r in with_e if r["gold_mapped"] and r[f"gold@{h}"] == r["gold_mapped"])
        sp = [r[f"space@{h}"] for r in with_e]
        ffg = sum(r[f"ff_gold@{h}"] for r in with_e)
        fff = sum(1 for r in with_e if r["gold_mapped"] and r[f"ff_gold@{h}"] == r["gold_mapped"])
        print(f"{h:>2} {g/max(1,gt):>9.1%} {full/max(1,len(with_e)):>9.1%} "
              f"{st.median(sp):>9.0f} {st.mean(sp):>9.0f} {ffg/max(1,gt):>7.1%} "
              f"{fff/max(1,len(with_e)):>8.1%}")

    print("\n===== 分母 B：全部可测题 =====")
    for h in HOPS:
        g = sum(r.get(f"gold@{h}", 0) for r in records)
        gt = sum(r["gold_mapped"] for r in records)
        full = sum(1 for r in records if r["gold_mapped"]
                   and r.get(f"gold@{h}", 0) == r["gold_mapped"])
        ffg = sum(r.get(f"ff_gold@{h}", 0) for r in records)
        print(f"  {h} 跳: gold 召回 {g/max(1,gt):.1%}  题目全可达 {full/max(1,tot):.1%}  "
              f"文件优先 {ffg/max(1,gt):.1%}")

    print("\n===== 多函数题的完整可达性 =====")
    for h in HOPS:
        ok = sum(1 for r in multi if r["has_entry"] and r["gold_mapped"]
                 and r.get(f"gold@{h}", 0) == r["gold_mapped"])
        print(f"  {h} 跳: {ok}/{len(multi)} = {ok/max(1,len(multi)):.1%}")

    print(f"\n总耗时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
