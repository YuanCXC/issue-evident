"""机制扩散判定的敏感性分析（post-hoc，非预注册）。

fanout.py 的机制键是「前缀族」规则，会漏判语义成对但前缀不同的目标：
  - revert_proxy_model_permissions / update_proxy_model_permissions（proxy 权限的撤销与更新）
  - _return_list_of_arrays / _return_single_array（同一装饰器的两个返回路径）
  - _make_hash_value / _num_seconds（同一 token 生成器的两个成员）
因此 fanout.py 报的 17.5% 是**下界**。本脚本用两种更宽的判据各算一遍，给出上界。

只用 labels 里的 (path, qualified_name)，不读 patch、不读 issue 正文。
"""
import json
import re
import sys
from collections import Counter

RUN = "E:/Code_Personal/Subject/evident/runs/early-probes/002/20261108T0117-mtcensus"

STOP_TOK = {"self", "cls", "the", "and", "for", "get", "set", "is", "has", "to",
            "from", "add", "remove", "update", "check", "validate", "do", "make"}


def split_name(q):
    return (q.rsplit(".", 1) if "." in q else ("<module>", q))


def tokens(name):
    parts = re.split(r"[_.]+", name)
    out = set()
    for p in parts:
        for sub in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+", p):
            s = sub.lower()
            if s not in STOP_TOK and len(s) >= 2:
                out.add(s)
    return out


def share_token(names):
    """是否存在一对目标共享 ≥1 个内容词（不含 stop token）。"""
    toks = [tokens(n) for n in names]
    for i in range(len(toks)):
        for j in range(i + 1, len(toks)):
            if toks[i] & toks[j]:
                return True
    return False


def all_share_one(names):
    """是否所有目标共享同一个词（更强的「同族」证据）。"""
    common = None
    for n in names:
        t = tokens(n)
        common = t if common is None else (common & t)
    return bool(common)


def main():
    rows = {}
    for nm, f in (("lite300", "labels_lite300.jsonl"), ("full2294", "labels_full2294.jsonl")):
        rows[nm] = [json.loads(l) for l in open(f"{RUN}/{f}", encoding="utf-8")]

    out = {}
    for nm, data in rows.items():
        multi = [r for r in data if r["m"]["S1"] >= 2]
        names = [[t[1] for t in r["targets"]["S1"]] for r in multi]
        pair_share = sum(1 for ns in names if share_token(ns))
        all_common = sum(1 for ns in names if all_share_one(ns))
        out[nm] = {
            "n_multi": len(multi),
            "fanout_prefix_rule": None,
            "any_pair_shares_token": pair_share,
            "any_pair_shares_token_share": round(pair_share / len(multi), 4),
            "all_share_one_token": all_common,
            "all_share_one_token_share": round(all_common / len(multi), 4),
        }
        print(f"\n=== {nm} 多目标题 n={len(multi)} ===")
        print(f"  存在某对目标共享内容词（宽口径上界）: {pair_share} "
              f"({pair_share/len(multi)*100:.1f}%)")
        print(f"  所有目标共享同一词（强同族证据）    : {all_common} "
              f"({all_common/len(multi)*100:.1f}%)")

    # 与 fanout.py 的严格口径合并
    try:
        fan = json.load(open(f"{RUN}/q1_fanout.json", encoding="utf-8"))
        for nm in ("lite300", "full2294"):
            n_multi = fan[nm]["n_multi"]
            strict = fan[nm]["counts"].get("mechanism_fanout", 0)
            out[nm]["fanout_prefix_rule"] = strict
            print(f"\n{nm}: 严格前缀族口径 mechanism_fanout = {strict}/{n_multi} "
                  f"({strict/n_multi*100:.1f}%)")
    except FileNotFoundError:
        print("q1_fanout.json 缺失，先跑 fanout.py")

    print("\n=== 结论 ===")
    print("严格口径（前缀族）低估扩散比例，因为语义成对但前缀不同的目标不会被归并。")
    print("宽口径（任一目标对共享内容词）给出上界，但它会把「同文件的两个不同职责」")
    print("也算成扩散（例如 Media.__add__ / Media.__getitem__ 共享 Media）。")
    print("真实比例在两者之间，本报告按区间引用，不取单点。")

    json.dump(out, open(f"{RUN}/q1_fanout_sensitivity.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n-> {RUN}/q1_fanout_sensitivity.json")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
