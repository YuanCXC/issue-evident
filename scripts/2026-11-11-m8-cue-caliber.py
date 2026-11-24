"""检验：'可用线索' 指标是否被构造拉平了。

S0_full 的可用线索只有 6.1%，远低于直觉。三种可能：
  (a) 未读 gold 的函数名本来就不出现在已读函数体里 —— 真实天花板低
  (b) 分母（未读 gold 名）太大，被大量根本无关的 gold 稀释
  (c) 匹配口径有问题（只按裸名精确匹配）

本探针分开测 (b)(c)，并改用「该题是否存在任何线索」的题级口径。
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0

ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def bare(qn):
    return qn.split(".")[-1]


def main():
    cache = json.loads((ROOT / "runs/early-probes/009-mechanism-library/bodies-cache.json")
                       .read_text(encoding="utf-8"))
    gold = E.load_gold(P0.lite_ids())
    print("题数 %d" % len(cache))
    print()

    n_task_with_unseen = 0
    n_task_any_cue = 0
    n_unseen_total = 0
    n_unseen_hit = 0
    # 只看「短名单内」的未读 gold —— B 臂真正可选的
    n_sl_total = 0
    n_sl_hit = 0
    n_task_sl = 0
    n_task_sl_cue = 0
    inbody_names = 0

    for rec in cache:
        iid = rec["iid"]
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        read = {(b["path"], b["qname"]) for b in rec["bodies"]}
        unseen = tgt - read
        sl = {(x["path"], x["qname"]) for x in rec.get("shortlist") or []}
        sl_unseen = unseen & sl
        txt = "\n".join(b["text"] or "" for b in rec["bodies"])
        ids = set(ID.findall(txt))
        inbody_names += len(ids)

        if unseen:
            n_task_with_unseen += 1
            n_unseen_total += len(unseen)
            hit = {q for (_, q) in unseen if bare(q) in ids}
            n_unseen_hit += len(hit)
            if hit:
                n_task_any_cue += 1
        if sl_unseen:
            n_task_sl += 1
            n_sl_total += len(sl_unseen)
            hit2 = {q for (_, q) in sl_unseen if bare(q) in ids}
            n_sl_hit += len(hit2)
            if hit2:
                n_task_sl_cue += 1

    print("== 口径 A：全部未读 gold（含短名单外）==")
    print("  有未读 gold 的题      %d" % n_task_with_unseen)
    print("  未读 gold 总数        %d" % n_unseen_total)
    print("  名字出现在已读体里     %d = %.1f%%" % (n_unseen_hit, 100.0 * n_unseen_hit / max(1, n_unseen_total)))
    print("  **题级：至少有一条线索** %d / %d = %.1f%%"
          % (n_task_any_cue, n_task_with_unseen,
             100.0 * n_task_any_cue / max(1, n_task_with_unseen)))
    print()
    print("== 口径 B：短名单内的未读 gold（B 臂真正可选）==")
    print("  题数                  %d" % n_task_sl)
    print("  gold 总数             %d" % n_sl_total)
    print("  名字出现在已读体里     %d = %.1f%%" % (n_sl_hit, 100.0 * n_sl_hit / max(1, n_sl_total)))
    print("  **题级：至少有一条线索** %d / %d = %.1f%%"
          % (n_task_sl_cue, n_task_sl, 100.0 * n_task_sl_cue / max(1, n_task_sl)))
    print()
    print("已读体里的唯一标识符总数 %d（平均 %.1f / 题）"
          % (inbody_names, inbody_names / max(1, len(cache))))


if __name__ == "__main__":
    main()
