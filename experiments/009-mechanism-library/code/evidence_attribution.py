"""B 项：证据归因。模型引用的函数体证据是否**真实存在**、是否足以支持判断。

回答三问
  E1 引用真实性：counter/support 判定的 `evidence` 字符串，能否在**该函数体的
     实际源码**中找到（逐字子串匹配）。找不到即为编造。
  E2 证据充分性：counter 判定所指的依据，是否真的与该函数有关（同一函数体）还是
     串到别的函数上了。
  E3 反证是否指向 gold：被 counter 的函数里，有多少是真正的 gold（即模型把
     正确位置判成了「反驳」）——这是最危险的错误。

数据：runs/early-probes/009-mechanism-library/*-M4F-ablation/result.json（含 B/S 两臂判断）
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                   / "experiments/009-mechanism-library/code"))
import evaluate as E
import pool as P0
import p1_access as P1

ROOT = Path(__file__).resolve().parents[1]
p = sorted((ROOT / "runs/early-probes/009-mechanism-library").glob("*-M4F-ablation/result.json"))[-1]
d = json.loads(p.read_text(encoding="utf-8"))
rows = d["per_task"]

lite = P0.lite_ids()
gold = E.load_gold(lite)


def gold_set(iid):
    out = set()
    for t in (gold[iid].get("targets") or []):
        if isinstance(t, (list, tuple)) and len(t) >= 2:
            out.add((t[0], t[1]))
        elif isinstance(t, dict):
            out.add((t.get("path") or t.get("p"), t.get("qname") or t.get("q")))
    return out


print(f"来源 {p.parent.name}")
print(f"题 {len(rows)}\n")

# 需要原始源码来验证 evidence 是否为逐字子串
worlds = {}
def get_world(iid):
    if iid not in worlds:
        terms, _ = P0.issue_terms(iid)
        w = P1.P1World(iid, enable=("open_pool", "structure", "source"))
        w.build(terms)
        worlds[iid] = w
    return worlds[iid]

stats = {
    "B": {"n": 0, "verbatim": 0, "missing": 0, "no_evidence": 0,
          "counter": 0, "counter_on_gold": 0, "support_on_gold": 0},
    "S": {"n": 0, "verbatim": 0, "missing": 0, "no_evidence": 0,
          "counter": 0, "counter_on_gold": 0, "support_on_gold": 0},
}
bad_cases = []

for r in rows:
    iid = r["iid"]
    gs = gold_set(iid)
    try:
        w = get_world(iid)
    except Exception as e:
        print(f"  ! {iid} 建 world 失败: {e}")
        continue
    for arm in ("B", "S"):
        for j in (r[arm]["judgments"] or []):
            key = (j["path"], j["qname"])
            st = stats[arm]
            st["n"] += 1
            if j["verdict"] == "counter":
                st["counter"] += 1
                if key in gs:
                    st["counter_on_gold"] += 1
            if j["verdict"] == "support" and key in gs:
                st["support_on_gold"] += 1

            ev = (j.get("evidence") or "").strip()
            if not ev:
                st["no_evidence"] += 1
                continue
            # 取该函数真实源码
            f = w.function(j["path"], j["qname"])
            body = w.read_function(f) if f else ""
            if not body:
                bad_cases.append((iid, arm, key, "无法取到源码"))
                continue
            norm_body = " ".join(body.split())
            norm_ev = " ".join(ev.split())
            if norm_ev in norm_body:
                st["verbatim"] += 1
            else:
                st["missing"] += 1
                bad_cases.append((iid, arm, key, ev[:100]))

for w in worlds.values():
    w.close()

print("===== E1 引用真实性（evidence 是否为函数体的逐字子串）=====")
for arm in ("B", "S"):
    st = stats[arm]
    checked = st["verbatim"] + st["missing"]
    print(f"  {arm}: 判断 {st['n']} 条，带 evidence {checked} 条，"
          f"空 evidence {st['no_evidence']} 条")
    if checked:
        print(f"     逐字命中 {st['verbatim']}/{checked} = {st['verbatim']/checked:.0%}"
              f"  找不到 {st['missing']} 条")

print("\n===== E2 反证指向 gold 的比例（最危险的错误）=====")
for arm in ("B", "S"):
    st = stats[arm]
    if st["counter"]:
        print(f"  {arm}: counter {st['counter']} 条，其中指向真 gold "
              f"{st['counter_on_gold']} 条 = "
              f"{st['counter_on_gold']/st['counter']:.0%}")
    else:
        print(f"  {arm}: 无 counter")

print("\n===== 找不到原文的证据样例 =====")
for c in bad_cases[:8]:
    print(f"  {c[0]} [{c[1]}] {c[2][1]}  evidence={c[3]!r}")

out = p.parent / "evidence_attribution.json"
out.write_text(json.dumps({"stats": stats, "bad_cases":
                           [[c[0], c[1], list(c[2]), c[3]] for c in bad_cases]},
                          ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\n产物 {out}")
