"""按位置分层的 AUC（Lead 要求：只报观察，不做解释）。

给两套：
  全体
  仅非 F1（排除 gold 天然在 F1 的题/对）
并注明各自 n_pos。
"""
import json, sys, collections
from pathlib import Path
ROOT = Path(r"E:\Code_Personal\Subject\evident")
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8")
import importlib.util
spec = importlib.util.spec_from_file_location("s2e", str(ROOT / "scripts/2026-11-10-m8-judge-s2e.py"))
s2e = importlib.util.module_from_spec(spec); spec.loader.exec_module(s2e)

d = sorted(ROOT.glob("runs/009-mechanism-library/*S2e-real100b"))[-1]
recs = [json.loads(l) for l in (d/"tasks.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
print("题数:", len(recs), " 唯一:", len({r["iid"] for r in recs}))
print()

def rows_at(recs, allow_f1=True):
    out = []
    for rec in recs:
        if not rec.get("effective"):
            continue
        order = rec.get("read_order") or []
        for j in rec.get("judgments") or []:
            try:
                pos = order.index(j["qname"]) + 1
            except ValueError:
                continue
            if not allow_f1 and pos == 1:
                continue
            out.append({"iid": rec["iid"], "is_gold": j["is_gold"],
                        "pos": pos, "v": 1.0 if (j["verdict"] == "responsible"
                                                 and j["verified"]) else 0.0,
                        "c": 1.0 if j["verdict"] == "responsible" else 0.0})
    return out


def rep(label, rows):
    pos = [r["v"] for r in rows if r["is_gold"]]
    neg = [r["v"] for r in rows if not r["is_gold"]]
    a = s2e.auc(pos, neg)
    ci, nv, ns = s2e.cluster_bootstrap_ci(rows, "v")
    pc = [r["c"] for r in rows if r["is_gold"]]
    nc = [r["c"] for r in rows if not r["is_gold"]]
    ac = s2e.auc(pc, nc)
    print("%-22s n_pos=%-4d n_neg=%-5d AUC(v)=%-7s CI=%-22s AUC(c)=%s" % (
          label, len(pos), len(neg), round(a, 4) if a else None,
          [round(x, 4) for x in ci] if ci else None, round(ac, 4) if ac else None))
    return len(pos)

print("=" * 118)
r_all = rows_at(recs, True)
n1 = rep("全体", r_all)
r_nf1 = rows_at(recs, False)
n2 = rep("仅非 F1", r_nf1)
r_f1 = [r for r in r_all if r["pos"] == 1]
n3 = rep("仅 F1", r_f1)
print("=" * 118)
print()
print("按 Lead 标准：n_pos >= 20 才报 AUC 数值，否则只报「功效不足」。")
print("  全体 n_pos=%d -> %s" % (n1, "可报" if n1 >= 20 else "**功效不足，不报数值**"))
print("  仅非F1 n_pos=%d -> %s" % (n2, "可报" if n2 >= 20 else "**功效不足，不报数值**"))
print("  仅F1  n_pos=%d -> %s" % (n3, "可报" if n3 >= 20 else "**功效不足，不报数值**"))