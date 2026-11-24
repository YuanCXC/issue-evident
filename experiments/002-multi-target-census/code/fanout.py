"""多目标扩散形态分析：区分「一个要求 → 多个实现点」与「多个独立要求」。

背景：抽查 issue 正文发现，多目标题里大量是「同一条行为要求要落到多个变体实现上」：
  - django-13757：1 条要求（SQLite/Oracle 不应匹配 JSON null）→ as_oracle + as_sqlite
  - pytest-5103：1 条要求（unroll all/any）→ visit_BinOp + visit_Call_35 + visit_Starred
  - sklearn-25638：1 条要求（支持 nullable dtype）→ is_multilabel + type_of_target
  - sphinx-8282：1 条要求 → ClassDocumenter/FunctionDocumenter/MethodDocumenter 三个同名方法

若这种「机制扩散」占主导，则目标数量 m 不是从 issue 文本预测出来的整数，
而是「该机制在源码中有多少个变体」——这是可以从修复前源码直接数出来的结构量。
这与「让模型猜 m」是完全不同的信息源。

本脚本纯静态、只读 labels，不读 issue 正文、不读 patch。
"""
import json
import re
import sys
from collections import Counter, defaultdict

RUN = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"


def split_name(qual):
    if "." in qual:
        c, m = qual.rsplit(".", 1)
        return c, m
    return "<module>", qual


def mechanism(qual):
    """「机制键」：同一机制的不同变体应有相同的键。

    三层归并：
      1) 有前缀族（_print_* / visit_* / as_* / _eval_* 等）→ 用族键
      2) 否则用方法名本身（跨类同名方法 = 同一机制的多个实现，如三个 Documenter.format_signature）
      3) 方法名含数字后缀的（visit_Call_35 / _Call_35）先剥后缀
    """
    cls, meth = split_name(qual)
    m = re.sub(r"_\d+$", "", meth)                     # visit_Call_35 -> visit_Call
    for pat, repl in (
        (r"^(_*)print_(.+)$", r"\1print_*"),
        (r"^(visit)_.+$", "visit_*"),
        (r"^(_*)eval_(.+)$", r"\1eval_*"),
        (r"^(as)_.+$", "as_*"),
        (r"^(_*)(?:get|set|is|has|to|from|add|remove|update|check|validate)_.+$", r"\1<verb>_*"),
        (r"^(_+)__\w+__$", "__dunder__"),
    ):
        if re.match(pat, m):
            return re.sub(pat, repl, m)
    return m


def classify(rec):
    tg = [tuple(t) for t in rec["targets"]["S1"]]
    m = len(tg)
    if m < 2:
        return "single_or_none", {}
    paths = {t[0] for t in tg}
    mechs = {mechanism(t[1]) for t in tg}
    classes = {split_name(t[1])[0] for t in tg}
    info = {"n_paths": len(paths), "n_classes": len(classes),
            "n_mechanisms": len(mechs), "mechanisms": sorted(mechs)}
    if len(paths) > 1:
        base = "cross_file"
    else:
        base = ""
    if len(mechs) == 1:
        # 同一机制在多个变体上重复 → 「一个要求，多个实现点」
        return (base + "/mechanism_fanout") if base else "mechanism_fanout", info
    if len(mechs) == m:
        # 每个目标机制都不同 → 「多个独立修复点」
        return (base + "/independent") if base else "independent", info
    return (base + "/mixed") if base else "mixed", info


def main():
    lite = [json.loads(l) for l in open(f"{RUN}/labels_lite300.jsonl", encoding="utf-8")]
    full = [json.loads(l) for l in open(f"{RUN}/labels_full2294.jsonl", encoding="utf-8")]

    out = {}
    for name, rows in (("lite300", lite), ("full2294", full)):
        c = Counter()
        detail = defaultdict(list)
        for r in rows:
            k, info = classify(r)
            c[k] += 1
            if r["m"]["S1"] >= 2:
                detail[k].append({"iid": r["iid"], "repo": r["repo"],
                                  "m": r["m"]["S1"],
                                  "targets": [t[1] for t in r["targets"]["S1"]],
                                  "info": info})
        n_multi = sum(c[k] for k in c if k not in ("single_or_none",))
        out[name] = {
            "counts": dict(c),
            "n_multi": n_multi,
            "fanout_share_of_multi": round(c.get("mechanism_fanout", 0) / n_multi, 4) if n_multi else None,
            "independent_share_of_multi": round(c.get("independent", 0) / n_multi, 4) if n_multi else None,
            "detail": {k: v for k, v in detail.items()},
        }
        print(f"\n=== {name} ===")
        for k in sorted(c, key=lambda x: -c[x]):
            print(f"  {k:28s} {c[k]:5d}")
        if n_multi:
            print(f"  多目标题 n={n_multi}")
            print(f"    mechanism_fanout: {c.get('mechanism_fanout', 0)} "
                  f"({c.get('mechanism_fanout', 0)/n_multi*100:.1f}%)")
            print(f"    independent     : {c.get('independent', 0)} "
                  f"({c.get('independent', 0)/n_multi*100:.1f}%)")

    print("\n=== Lite 机制扩散样例（一个要求落在多个变体上）===")
    for d in out["lite300"]["detail"].get("mechanism_fanout", [])[:12]:
        print(f"  m={d['m']} {d['iid']}")
        print(f"       {d['targets']}")

    print("\n=== Lite 独立修复点样例（多个机制各改一处）===")
    for d in out["lite300"]["detail"].get("independent", [])[:8]:
        print(f"  m={d['m']} {d['iid']}")
        print(f"       {d['targets']}")

    json.dump(out, open(f"{RUN}/q1_fanout.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n-> {RUN}/q1_fanout.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
