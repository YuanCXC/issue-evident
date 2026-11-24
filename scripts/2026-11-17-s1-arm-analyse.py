"""028 读数分析：显著性、互补性、以及 req 臂的退化诊断。

针对三件事：
  1. 每对臂在 K=10 上的 McNemar 配对检验（同一批 300 题，配对二元结果）；
  2. 互补性的具体构成（谁带回谁漏掉的题）；
  3. `req` 臂退化后的正确读法。
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

from pool import tokenize_text

RUN = ROOT / "runs/s1-file-selection/028-curaloc-s1-replacement-precheck/20261117-s1replace300"
REQ = ROOT / "baselines/beta-localizer/inputs/requirements_merged.jsonl"
KS = (1, 3, 5, 10, 15)


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def binom_p(wins, losses):
    """双侧精确二项检验：H0 为 wins 与 losses 各占一半。"""
    total = wins + losses
    if total == 0:
        return 1.0
    tail = sum(math.comb(total, i) for i in range(min(wins, losses) + 1)) / 2 ** total
    return min(1.0, 2 * tail)


def main():
    records = list(rows(RUN / "rows.jsonl"))
    print(f"tasks {len(records)}  gold files {sum(len(r['gold_files']) for r in records)}")
    arms = list(records[0]["arms"])

    print("\n=== 全量命中表 ===")
    header = "  {:<22s}".format("arm") + "".join(f"@{k:<6d}" for k in KS)
    print(header)
    for arm in arms:
        cells = "".join(f"{sum(r['arms'][arm][i] for r in records):<7d}" for i in range(len(KS)))
        print("  {:<22s}{}".format(arm, cells))

    print("\n=== K=10 的 McNemar 配对检验（win=左臂对/右臂错）===")
    pairs = [("plain", "curaloc_10"), ("req", "curaloc_10"), ("req", "plain"),
             ("nominated", "curaloc_10"), ("only_ownership", "nominated"),
             ("curaloc_union_plain", "plain"), ("curaloc_union_req", "req"),
             ("curaloc_union_plain", "curaloc_10"), ("req_plain", "plain")]
    for left, right in pairs:
        l = [r["arms"][left][3] for r in records]
        rr = [r["arms"][right][3] for r in records]
        win = sum(1 for a, b in zip(l, rr) if a and not b)
        loss = sum(1 for a, b in zip(l, rr) if b and not a)
        p = binom_p(win, loss)
        mark = "**" if p < 0.01 else ("*" if p < 0.05 else "")
        print(f"  {left:22s} vs {right:20s} win={win:3d} loss={loss:3d} p={p:.4f} {mark}")

    print("\n=== 每 K 的 CuraLoc vs plain 方向 ===")
    for i, k in enumerate(KS):
        c = sum(r["arms"]["curaloc_10"][i] for r in records)
        p = sum(r["arms"]["plain"][i] for r in records)
        diff = p - c
        print(f"  K={k:<3d} curaloc={c:3d}  plain={p:3d}  diff={diff:+4d}  "
              f"{'plain 更好' if diff > 0 else ('curaloc 更好' if diff < 0 else '持平')}")

    print("\n=== req 臂的退化诊断 ===")
    index = {}
    for record in rows(REQ):
        index.setdefault(record["instance_id"], record["requirements"])
    claim_terms, evidence_terms, combined = [], [], []
    for record in records:
        for item in index.get(record["iid"], [{"claim": "", "issue_evidence": ""}]):
            claim_terms.append(len(tokenize_text(item.get("claim") or "")))
            evidence_terms.append(len(tokenize_text(item.get("issue_evidence") or "")))
            combined.append(len(tokenize_text((item.get("claim") or "") + " "
                                              + (item.get("issue_evidence") or ""))))
    for name, values in (("claim", claim_terms), ("issue_evidence", evidence_terms),
                         ("combined", combined)):
        zero = sum(1 for x in values if x == 0)
        print(f"  {name:16s} 条数 {len(values):5d} 均值 {sum(values)/max(1,len(values)):5.2f} 词 "
              f"为 0 的 {zero:4d} ({zero/max(1,len(values)):.1%})")
    print("  → claim 是中文，英文分词器几乎取不到词；req 臂实际是 issue_evidence 检索。")

    print("\n=== 互补性构成（K=10，逐题）===")
    for left, right in (("curaloc_10", "plain"), ("curaloc_10", "req")):
        left_only = [r["iid"] for r in records
                     if r["arms"][left][3] and not r["arms"][right][3]]
        right_only = [r["iid"] for r in records
                      if r["arms"][right][3] and not r["arms"][left][3]]
        print(f"  {left} 独有 {len(left_only)} 题 / {right} 独有 {len(right_only)} 题")
        repo = Counter(iid.split("__")[0] for iid in left_only)
        repo2 = Counter(iid.split("__")[0] for iid in right_only)
        print(f"    左独有 按仓库: {dict(repo.most_common(6))}")
        print(f"    右独有 按仓库: {dict(repo2.most_common(6))}")

    print("\n=== 三个视角的独立价值（K=10）===")
    for arm in ("only_ownership", "only_execution", "only_enforcement", "nominated"):
        hits = {r["iid"] for r in records if r["arms"][arm][3]}
        print(f"  {arm:18s} {len(hits):3d}")
    own = {r["iid"] for r in records if r["arms"]["only_ownership"][3]}
    nom = {r["iid"] for r in records if r["arms"]["nominated"][3]}
    print(f"  并集 219 − ownership 单视角 215 = 三视角投票净增 {len(nom) - len(own)} 题")
    print(f"  并集里 ownership 未覆盖的：{len(nom - own)} 题")


if __name__ == "__main__":
    main()
