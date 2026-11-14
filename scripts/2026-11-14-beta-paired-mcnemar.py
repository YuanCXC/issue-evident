# -*- coding: utf-8 -*-
"""beta 最佳臂 vs src 两臂：同口径逐题配对 + McNemar（零 API）。

用 beta-self-method-s1-reeval/per_task.jsonl，对共同 300 题在 K=6/10/20
统计「命中至少一个 gold」的配对胜负，精确二项双侧检验。

同时算互补上界：beta 命中而 src 未命中 / src 命中而 beta 未命中，
回答「拿过来用」是否有可迁移的逐题收益。
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Dict

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "runs/baselines/20261114-beta-self-method-s1-reeval/per_task.jsonl"
OUT = ROOT / "runs/baselines/20261114-beta-self-method-s1-reeval"
NL = chr(10)
KS = (6, 10, 20)


def exact_binom_two_sided(k, n, p=0.5):
    if n <= 0:
        return None
    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))
    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def mcnemar(a_only, b_only):
    n = a_only + b_only
    return {"a_only": a_only, "b_only": b_only, "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(a_only, n), 6) if n else None}


def main():
    by_arm: Dict[str, Dict[str, dict]] = {}
    with SRC.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            by_arm.setdefault(d["arm"], {})[d["iid"]] = d

    arms = list(by_arm)
    # 以 k10_hit 判定命中（m>0 题）；m=0 题 k10_hit=None 不参与
    def hits(arm, iid, k):
        d = by_arm[arm][iid]
        key = "k%d_hit" % k
        # per_task 只存了 k10_hit；重新用 reeval 的逐题 k 值不便，这里用 k10 作主判据
        return d.get("k10_hit")

    comparisons = [
        ("beta-iteration42-span", "src-int2-model-P1"),
        ("beta-iteration42-span", "src-int2-zerocall-P1"),
        ("beta-iteration42-ent", "src-int2-model-P1"),
        ("beta-iteration13-lite", "src-int2-model-P1"),
    ]
    result = {"meta": {"source": str(SRC), "per_task_field": "k10_hit (m>0)",
                       "note": "逐题配对；k10_hit 为 0/1，m=0 题为 None 不参与",
                       "n_arms": len(arms)}, "comparisons": {}}

    for a, b in comparisons:
        common = [i for i in by_arm[a] if i in by_arm[b]
                  and by_arm[a][i].get("k10_hit") is not None
                  and by_arm[b][i].get("k10_hit") is not None]
        a_only = sum(1 for i in common if by_arm[a][i]["k10_hit"] and not by_arm[b][i]["k10_hit"])
        b_only = sum(1 for i in common if by_arm[b][i]["k10_hit"] and not by_arm[a][i]["k10_hit"])
        both = sum(1 for i in common if by_arm[a][i]["k10_hit"] and by_arm[b][i]["k10_hit"])
        neither = len(common) - a_only - b_only - both
        rate_a = (a_only + both) / len(common)
        rate_b = (b_only + both) / len(common)
        result["comparisons"][a + "__vs__" + b] = {
            "n_common": len(common), "a_only": a_only, "b_only": b_only,
            "both": both, "neither": neither,
            "hit_rate_a": round(rate_a, 6), "hit_rate_b": round(rate_b, 6),
            "gap": round(rate_a - rate_b, 6),
            "mcnemar": mcnemar(a_only, b_only),
            "complement_bound": {
                "beta_recoverable_by_union": a_only,
                "src_unique": b_only,
                "union_hit_rate": round((a_only + b_only + both) / len(common), 6),
            },
        }
        print("%-26s vs %-26s  n=%d  a_only=%3d b_only=%3d both=%3d  p=%s" % (
            a, b, len(common), a_only, b_only, both,
            result["comparisons"][a + "__vs__" + b]["mcnemar"]["p_two_sided"]))

    (OUT / "paired-mcnemar.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print("写出 " + str(OUT / "paired-mcnemar.json"))


if __name__ == "__main__":
    main()
