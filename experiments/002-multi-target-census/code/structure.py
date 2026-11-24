"""多目标普查 · 目标集合结构分析（只读 labels + problem_statement，不读 patch）

回答：多目标题的「多」是什么形态？
  - 同族批量改写（同一个命名族的兄弟方法，如 _print_* / visit_* / as_*）
  - 成对方法（同一类里两个承担对称职责的方法）
  - 跨类同文件（同一文件里两个不同类的同名/对称方法）
  - 跨文件
用于判断「每增加一个目标是否需要独立的修复责任证据」，而不是简单同族扩展。

只读：runs/early-probes/002 的 labels + test.jsonl 的 problem_statement。不读 patch。
"""
import json
import re
import sys
from collections import Counter, defaultdict

LITE = "E:/Code_Personal/Subject/evident/data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = "E:/Code_Personal/Subject/evident/data/原始数据/SWE-bench/jsonl/test.jsonl"
RUN = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"

# 命名族模式：把「同一套机制的不同变体」归到一族
FAMILY_PATTERNS = [
    (re.compile(r"^(_*)print_(\w+)$"), r"\1print_*"),
    (re.compile(r"^visit_(\w+)$"), "visit_*"),
    (re.compile(r"^(_*)eval_(\w+)$"), r"\1eval_*"),
    (re.compile(r"^as_(\w+)$"), "as_*"),
    (re.compile(r"^(_*)get_(\w+)$"), r"\1get_*"),
    (re.compile(r"^(_*)set_(\w+)$"), r"\1set_*"),
    (re.compile(r"^(_*)is_(\w+)$"), r"\1is_*"),
    (re.compile(r"^(_*)has_(\w+)$"), r"\1has_*"),
    (re.compile(r"^(_*)to_(\w+)$"), r"\1to_*"),
    (re.compile(r"^(_*)from_(\w+)$"), r"\1from_*"),
    (re.compile(r"^(_*)add_(\w+)$"), r"\1add_*"),
    (re.compile(r"^(_*)remove_(\w+)$"), r"\1remove_*"),
]


def family(method_name):
    """返回方法的「族键」。同族 = 同一套机制的不同变体。"""
    n = method_name
    for pat, repl in FAMILY_PATTERNS:
        if pat.match(n):
            return pat.sub(repl, n)
    return n          # 不成族：自己就是一族


def split_name(qual):
    """'Class.method' -> ('Class', 'method')；模块级函数 -> ('<module>', name)"""
    if "." in qual:
        c, m = qual.rsplit(".", 1)
        return c, m
    return "<module>", qual


def classify(rec):
    tg = [tuple(t) for t in rec["targets"]["S1"]]
    m = len(tg)
    if m == 0:
        return "m0_no_symbol_target", {}
    if m == 1:
        return "single", {}

    paths = {t[0] for t in tg}
    classes = {split_name(t[1])[0] for t in tg}
    fams = {family(split_name(t[1])[1]) for t in tg}
    info = {"n_paths": len(paths), "n_classes": len(classes), "n_families": len(fams)}

    if len(paths) > 1:
        return "cross_file", info
    if len(classes) > 1:
        return "cross_class_same_file", info
    # 同一类内
    if len(fams) == 1:
        return "same_class_same_family", info      # 同族批量改写
    return "same_class_diff_family", info          # 同类内不同职责


def main():
    lite = {t["instance_id"]: t for t in json.load(
        open(LITE, encoding="utf-8"))["tasks"]}
    ids = set(lite)
    ps = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["instance_id"] in ids:
                ps[d["instance_id"]] = d.get("problem_statement") or ""

    out = {"lite300": {}, "by_m": {}}
    rows = [json.loads(l) for l in open(f"{RUN}/labels_lite300.jsonl", encoding="utf-8")]

    c = Counter()
    detail = defaultdict(list)
    for r in rows:
        k, info = classify(r)
        c[k] += 1
        if k not in ("single", "m0_no_symbol_target"):
            detail[k].append({
                "iid": r["iid"], "repo": r["repo"], "m": r["m"]["S1"],
                "targets": [t[1] for t in r["targets"]["S1"]],
                "info": info,
            })

    total = len(rows)
    out["lite300"]["shape_counts"] = dict(c)
    out["lite300"]["shape_share"] = {k: round(v / total, 4) for k, v in c.items()}
    out["lite300"]["multitarget_only_share"] = {
        k: round(c[k] / sum(v for kk, v in c.items() if kk not in ("single", "m0_no_symbol_target")), 4)
        for k in c if k not in ("single", "m0_no_symbol_target")
    }
    out["lite300"]["detail"] = {k: v for k, v in detail.items()}

    # issue 正文长度 vs 形态（不读 patch，只用 problem_statement）
    lens = defaultdict(list)
    for r in rows:
        k, _ = classify(r)
        lens[k].append(len(ps[r["iid"]]))
    out["issue_len_by_shape"] = {
        k: {"n": len(v), "median": sorted(v)[len(v) // 2], "mean": round(sum(v) / len(v), 1)}
        for k, v in lens.items()
    }

    print("=== Lite 300 目标集合形态 ===")
    for k in sorted(c, key=lambda x: -c[x]):
        print(f"  {k:26s} {c[k]:4d}  {c[k]/total*100:5.1f}%")
    print()
    mt = sum(v for k, v in c.items() if k not in ("single", "m0_no_symbol_target"))
    print(f"多目标题（m>=2）= {mt}")
    for k in ("same_class_same_family", "same_class_diff_family",
              "cross_class_same_file", "cross_file"):
        if c.get(k):
            print(f"  {k:26s} {c[k]:4d}  占多目标 {c[k]/mt*100:5.1f}%")
    print()
    print("=== issue 正文字符数（按形态）===")
    for k, v in sorted(out["issue_len_by_shape"].items(), key=lambda x: -x[1]["n"]):
        print(f"  {k:26s} n={v['n']:3d}  median={v['median']:5d}  mean={v['mean']:7.1f}")
    print()
    print("=== 同族批量改写的典型（这批最像「一个要求 → 多个函数」）===")
    for d in detail.get("same_class_same_family", [])[:5]:
        print(" ", d["iid"], d["targets"])

    json.dump(out, open(f"{RUN}/q1_structure.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n-> {RUN}/q1_structure.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
