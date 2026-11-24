"""零调用探针：未进前 10 的 gold 函数，是否与前 10 中的非 gold 函数有直接调用关系。

对照：同文件、非 gold、名次相近的函数，同样统计与前 10 的直接调用关系，算提升度。
只读 data/ 与 runs/，不写回。
"""
import ast, gzip, json, random, sqlite3, sys, warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = f"file:{ROOT / 'data/原始数据/repository_runtime_benchmark.sqlite3'}?mode=ro&immutable=1"
XC = ROOT / "runs/early-probes/007-预研/20261108T1838-xcheck/xcheck_l3.jsonl"
PC = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
K = 10
random.seed(20261109)
warnings.filterwarnings("ignore", category=SyntaxWarning)  # 来自被解析的仓库源码，不影响结果

gold = {}
for l in XC.open(encoding="utf-8"):
    r = json.loads(l)
    gold[r["iid"]] = r["per_gf"]
pools = {}
with gzip.open(PC, "rt", encoding="utf-8") as f:
    for l in f:
        d = json.loads(l)
        pools[d["iid"]] = d

con = sqlite3.connect(DB, uri=True)

def file_content(sid, path):
    row = con.execute(
        "SELECT f.payload_json FROM snapshot_file_memberships m JOIN file_versions f "
        "ON f.file_version_id=m.file_version_id WHERE m.snapshot_id=? AND m.path=?", (sid, path)).fetchone()
    return (json.loads(row[0]).get("content") or "") if row else ""

def units(sid, path):
    rows = con.execute(
        "SELECT e.payload_json FROM snapshot_file_memberships m JOIN evidence_units e "
        "ON e.file_version_id=m.file_version_id WHERE m.snapshot_id=? AND m.path=? "
        "AND e.unit_type IN ('function','method')", (sid, path)).fetchall()
    out = []
    for (pj,) in rows:
        u = json.loads(pj)
        out.append((u.get("qualified_name"), u.get("start_line"), u.get("end_line")))
    return out

def calls_in(src):
    try:
        t = ast.parse(src)
    except SyntaxError:
        import textwrap
        try:
            t = ast.parse(textwrap.dedent(src))
        except SyntaxError:
            return None
    names = set()
    for n in ast.walk(t):
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Name):
                names.add(fn.id)
            elif isinstance(fn, ast.Attribute):
                names.add(fn.attr)
    return names

cache = {}
def body(sid, path, s, e):
    key = (sid, path)
    if key not in cache:
        cache[key] = file_content(sid, path).splitlines()
    return "\n".join(cache[key][s - 1:e])

def short(q):
    return (q or "").split(".")[-1]

def link(sid, a, b):
    """a=(path,qname,s,e) b 同；返回 'calls' / 'called_by' / None（按名字，近似）"""
    ca = calls_in(body(sid, a[0], a[2], a[3])) or set()
    cb = calls_in(body(sid, b[0], b[2], b[3])) or set()
    if short(b[1]) in ca:
        return "anchor_calls_target"   # a 是前 10 函数时：前 10 调用目标
    if short(a[1]) in cb:
        return "target_calls_anchor"
    return None

stat = Counter()
ctrl = Counter()
kinds = Counter()
for iid, gfs in gold.items():
    p = pools.get(iid)
    if not p:
        continue
    sid = p["snapshot_id"]
    top = p["pool"][:K]
    gset = {(g["p"], g["q"]) for g in gfs}
    top_ng = [(t["path"], t["qname"], t["start"], t["end"]) for t in top if (t["path"], t["qname"]) not in gset]
    for g in gfs:
        if g["global_rank"] <= K:
            continue
        us = {q: (s, e) for q, s, e in units(sid, g["p"])}
        if g["q"] not in us:
            continue
        stat["missed_gold"] += 1
        same_file_top = [a for a in top_ng if a[0] == g["p"]]
        if same_file_top:
            stat["missed_gold_file_in_top10"] += 1
        tg = (g["p"], g["q"], *us[g["q"]])
        hit = None
        for a in top_ng:
            hit = link(sid, a, tg)
            if hit:
                break
        if hit:
            stat["missed_gold_linked"] += 1
            kinds[hit] += 1
        # 对照：同文件随机抽 3 个非 gold、非前 10 的函数
        pool_q = [q for q in us if (g["p"], q) not in gset and (g["p"], q) not in {(a[0], a[1]) for a in top_ng}]
        for q in random.sample(pool_q, min(3, len(pool_q))):
            ctrl["n"] += 1
            c = (g["p"], q, *us[q])
            if any(link(sid, a, c) for a in top_ng):
                ctrl["linked"] += 1

print(dict(stat))
print("gold link kinds", dict(kinds))
print("control", dict(ctrl))
g_rate = stat["missed_gold_linked"] / max(1, stat["missed_gold"])
c_rate = ctrl["linked"] / max(1, ctrl["n"])
print(f"gold linked rate {g_rate:.3f}  control rate {c_rate:.3f}  lift {g_rate / max(1e-9, c_rate):.2f}")
