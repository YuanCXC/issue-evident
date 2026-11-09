"""M4 完整信息流核查：当前实现在哪一环、缺哪一环。

方法：打补丁计数，不读代码猜。每个环节记录「是否调用模型 / 是否读源码 / 输出什么」。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/009-mechanism-library/code"))

import p1_access as P1
import pool as P0
import trace as TRACE
import m4_curaloc as M4MOD

iid = sys.argv[1] if len(sys.argv) > 1 else "django__django-11001"
terms, text = P0.issue_terms(iid)

m = M4MOD.M4()
events = []

# 打补丁：记录 plan / execute / rank / 源码读取
orig_plan = m.plan
orig_exec = m.execute
orig_rank = m.rank


def plan_hook(world, q_terms, txt, cand_files):
    r = orig_plan(world, q_terms, txt, cand_files)
    events.append({
        "stage": "1-plan", "model_call": True,
        "sees": "issue + 紧凑描述(签名截断110字符)",
        "n_cand_files": len(cand_files),
        "out": {k: (v if k != "start" else (v or {}).get("qname"))
                for k, v in (r[0] or {}).items()} if r[0] else None,
    })
    return r


def exec_hook(world, plan, idx, budget=10):
    out = orig_exec(world, plan, idx, budget)
    events.append({
        "stage": "2-execute", "model_call": False,
        "sees": "plan + 结构关系",
        "n_out": len(out),
        "out": [f["qname"] for f in out[:6]],
    })
    return out


def rank_hook(world, plan, cands, budget=10):
    r = orig_rank(world, plan, cands, budget)
    events.append({
        "stage": "3-rank", "model_call": False,
        "sees": "编辑假设词面 + s0_rank（**无源码**）",
        "n_in": len(cands), "n_out": len(r),
        "out": [f["qname"] for f in r[:6]],
    })
    return r


m.plan = plan_hook
m.execute = exec_hook
m.rank = rank_hook

tr = TRACE.Trace(iid=iid)
w = P1.P1World(iid, enable=("open_pool", "structure", "source"), trace=tr)
try:
    w.build(terms)
    pred = m.run_world(w, terms, text, budget=10)
    ledger = w.ledger.summary()
finally:
    w.close()

print(f"题 {iid}\n")
print("===== 信息流（M4 当前实现）=====")
for e in events:
    tag = "模型调用" if e["model_call"] else "确定性"
    print(f"\n[{e['stage']}] {tag}")
    print(f"  输入: {e['sees']}")
    for k, v in e.items():
        if k not in ("stage", "model_call", "sees"):
            print(f"  {k}: {v}")

print(f"\n最终 top-10: {[q for _, q in pred][:6]} ...")
print(f"\n成本 ledger: {ledger}")

print("\n===== 轨迹清点 =====")
st = tr.stats()
print(f"  记录 {st['n_records']} 条, 内容读取 {st['n_reads']} 条")
print(f"  调用来源: {st['ops']}")
print(f"  判断分布: {st['judgments']}")
print(f"  读函数体了几次: "
      f"{sum(1 for r in tr.records if r['op'] == 'read_function')}")

print("\n===== 结论 =====")
n_model = sum(1 for e in events if e["model_call"])
n_body = sum(1 for r in tr.records if r["op"] == "read_function")
print(f"  模型调用次数: {n_model}（plan 1 次）")
print(f"  函数体读取次数: {n_body}")
print(f"  最终排序是否用模型: 否（rank 是确定性词面 + s0_rank）")
if n_body == 0:
    print("  → **没有任何函数体进入任何一环**；rank 阶段完全看不到源码")
if n_model == 1:
    print("  → **不存在「第二次模型决策」**：读完（其实是signature_of）后不调模型")
