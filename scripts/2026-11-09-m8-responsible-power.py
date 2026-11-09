"""S1g：已读函数里，被判 responsible 的有没有更可能是 gold（零 API、有 gold 参与统计）。

为什么测这个
------------
S1e 已判 STOP：从 issue 文本派生的锚点族无法给出超出 BM25 的转向依据。
那么唯一还可能提供转向依据的信息是**源码证据本身**——模型读到函数体后产生的
responsible / not_responsible，它不来自 issue 文本。

但这条链有个鸡生蛋问题：证据只能作用于已读函数，而读序要靠证据改变就得先有证据。
所以真正的第一关不是「轮数够不够」，而是：
**在同一批已读函数里，被判 responsible 的，是 gold 的可能性是否高于其它函数。**

若这个量就已经接近随机（AUC ≈ 0.5），后面所有轮次设计都无从谈起。

预注册（S1f 功效核算之后写死）
--------------------------------
  分母        已读且被判过的函数（不是全部已读）；负例 = 已读且被判过、非 gold
  指标        AUC（responsible 指示变量对 gold 的区分度）
  样本不足     n_pos < 20 时只报「功效不足」，不报「接近随机」
  判定线      仅在 n_pos >= 20 时才允许判定：
                AUC < 0.55  -> 判断无判别力（这才是「闭环不成立」的支持证据）
                AUC >= 0.65 -> 判断有判别力，转向设计值得继续
                0.55-0.65   -> 边缘，扩样本

桩，不是真模型
--------------
本脚本用**确定性桩**产生判断，因为本轮零 API。桩有两种：
  oracle   桩「完美」：gold 判 responsible，其余 not_responsible -> AUC 应 = 1.0
  random   桩随机：按固定随机数给 verdict -> AUC 应 ≈ 0.5
  rare     桩稀疏：每题最多 1 个 responsible（模拟模型判不准）-> AUC 应 ≈ 0.5

**本脚本测的是度量与流程是否可靠，不是模型判别力。** 真模型判别力必须真实调用
才能测，且按 S1f 至少需要 100 题。写明这一点，防止把这里的数读成模型结论。

用法
----
    python scripts/2026-11-09-m8-responsible-power.py --n 100 --stub oracle
    python scripts/2026-11-09-m8-responsible-power.py --n 100 --stub random
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

import pool as P0
import p1_access as P1
import evaluate as E
import m8_constraint_adaptive as M8

from importlib.machinery import SourceFileLoader
_probe = SourceFileLoader(
    "m8_stall_probe", str(ROOT / "scripts/2026-11-09-m8-stall-probe.py"),
).load_module()

N_POS_MIN = 20


def make_judge_stub(gold_keys, mode, seed=20261109):
    """确定性判断桩。gold_keys 只用于 oracle 桩——它模拟「完美判断」，
    不是让机制看到 gold：桩之外的任何代码路径都拿不到 gold。"""
    rng = random.Random(seed)

    def stub(prompt, max_tokens=400):
        import re
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            cons = [{"cid": "C%d" % (i + 1), "trigger": "t", "actual": "a",
                     "expected": "e", "anchors": ["main"], "source_span": "s"}
                    for i in range(3)]
            return ({"constraints": cons, "start_symbol": "S1",
                     "relation": "none", "edit_hypothesis": "h"}, {})
        fmap = {fk: (p, q) for fk, p, q in
                re.findall(r"\[(F\d+)\] path=(\S+) symbol=(\S+)", prompt)}
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        js = []
        for fk, (path, qn) in sorted(fmap.items()):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            if not ev:
                continue
            hit = (path, qn) in gold_keys
            if mode == "oracle":
                v = "responsible" if hit else "not_responsible"
            elif mode == "rare":
                v = ("responsible" if (fk == "F1" and hit) else "not_responsible")
            else:
                v = "responsible" if rng.random() < 0.1 else "not_responsible"
            for ck in cmap:
                js.append({"f": fk, "c": ck, "verdict": v, "evidence": ev})
        return ({"judgments": js}, {})

    return stub


def auc(pos, neg):
    """AUC by rank sum (Mann-Whitney)。pos/neg 是分数列表。"""
    if not pos or not neg:
        return None
    allv = [(s, 1) for s in pos] + [(s, 0) for s in neg]
    allv.sort()
    rank_sum = 0.0
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            if allv[k][1] == 1:
                rank_sum += avg_rank
        i = j + 1
    n1, n2 = len(pos), len(neg)
    return (rank_sum - n1 * (n1 + 1) / 2.0) / (n1 * n2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--stub", default="oracle",
                    choices=("oracle", "random", "rare"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    gold = E.load_gold(P0.lite_ids())
    iids = sorted(gold)[: args.n]
    pos, neg = [], []
    n_read = n_pos_all = 0
    n_error = 0

    for iid in iids:
        g = gold[iid]
        gs = set(tuple(x) for x in g["targets"])
        if not gs:
            continue
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid)
            try:
                w.build(terms)
                m = M8.get_arm("A2")()
                m.caller = make_judge_stub(gs, args.stub)
                m.run_world(w, terms, text, budget=10)
            finally:
                w.close()
        except Exception:
            n_error += 1
            continue
        st = getattr(m, "last_state", None)
        if st is None:
            continue
        for key, fs in st.funcs.items():
            if not fs.read or not fs.judged:
                continue
            n_read += 1
            is_gold = key in gs
            resp = 1.0 if fs.claimed["responsible"] else 0.0
            (pos if is_gold else neg).append(resp)
            if is_gold:
                n_pos_all += 1

    a = auc(pos, neg)
    print("=" * 78)
    print("S1g responsible 判别力（桩=%s；%d 题；零 API）" % (args.stub, len(iids)))
    print("=" * 78)
    print("  已读且被判过的函数 %d" % n_read)
    print("  其中 gold %d  (%.2f%%)" % (n_pos_all, 100.0 * n_pos_all / max(1, n_read)))
    print("  异常题 %d" % n_error)
    print("  AUC = %s" % (("%.4f" % a) if a is not None else "n/a"))
    print("")
    if n_pos_all < N_POS_MIN:
        print("  判定：**功效不足**（n_pos=%d < %d）。无论 AUC 为何，" % (n_pos_all, N_POS_MIN))
        print("        只能报功效不足，不得报「接近随机」。")
    elif a is None:
        print("  判定：无法计算（正例或负例为空）")
    elif a < 0.55:
        print("  判定：判断无判别力")
    elif a >= 0.65:
        print("  判定：判断有判别力")
    else:
        print("  判定：边缘，需扩样本")
    print("=" * 78)
    print("注意：本脚本用确定性桩，测的是**度量与流程是否可靠**，")
    print("      不是模型判别力。真模型判别力须真实调用，且按 S1f 至少 100 题。")

    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"stub": args.stub, "n_task": len(iids),
                                 "n_read": n_read, "n_pos": n_pos_all,
                                 "auc": a, "n_pos_min": N_POS_MIN},
                                ensure_ascii=False, indent=2), encoding="utf-8")
        print("产物 %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())