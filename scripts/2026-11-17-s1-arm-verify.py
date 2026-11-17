"""028 读数核对：断言 A2/A3 + 需求臂的口径诊断。

三个问题：
  1. A2：`nominated` 臂 @15 与 027 的 231 不等，是缺陷还是截断口径？
  2. A3：226 这个数与 012 的哪个字段对应？
  3. `req` 臂的 `claim` 是中文，英文分词器能从中取到多少词？
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

from pool import tokenize_text
from src.evaluation.gold import load_gold

RUN = ROOT / "baselines/curaloc/runs/20261116T003720-siliconflow-lite300"
REQ = ROOT / "baselines/beta-localizer/inputs/requirements_merged.jsonl"
PERSPECTIVES = ("ownership", "execution", "enforcement")


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def parse(text):
    for attempt in (text.strip(), text.strip().split("\n", 1)[-1].removesuffix("```").strip()):
        try:
            value = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def main():
    baseline = {row["iid"]: row for row in rows(RUN / "rows.jsonl") if row.get("outcome") == "ok"}
    gold = load_gold(baseline)
    replies = {row["iid"]: row["text"] for row in rows(RUN / "requests.jsonl")
               if row.get("stage") == "files" and row.get("status") == "ok"}

    # --- A2：nominated 全量并集（不截断）vs @15 截断 ---
    full_hit = trunc_hit = 0
    sizes = []
    for iid, text in replies.items():
        parsed = parse(text) or {}
        union, seen = [], set()
        for perspective in PERSPECTIVES:
            for vote in (parsed.get(perspective) or []):
                if isinstance(vote, dict) and isinstance(vote.get("path"), str):
                    path = vote["path"]
                    if path not in seen:
                        seen.add(path)
                        union.append(path)
        sizes.append(len(union))
        files = set(gold[iid].gold_files)
        if set(union) & files:
            full_hit += 1
        if set(union[:15]) & files:
            trunc_hit += 1
    print(f"A2  nominated 全量并集        = {full_hit}/300   (027 报 231)")
    print(f"A2  nominated 截断到前 15     = {trunc_hit}/300   (本轮落盘的臂值 228)")
    print(f"    union 长度           sum={sum(sizes)} med={sorted(sizes)[len(sizes)//2]} "
          f"max={max(sizes)}  >15 的题={sum(1 for x in sizes if x > 15)}")
    print()

    # --- A3：226 到底是哪个字段 ---
    summary = json.loads((RUN / "summary.json").read_text(encoding="utf-8"))
    diagnostics = summary["diagnostics"]
    scoped_hit = sum(row["scoped_file_hit"] for row in diagnostics)
    output_hit = sum(row["file_hit_at_10"] for row in diagnostics)
    print(f"A3  diagnostics.scoped_file_hit        = {scoped_hit}/300   ← 本轮 curaloc_10@10 复现值")
    print(f"A3  diagnostics.file_hit_at_10         = {output_hit}/300   "
          f"(summary.file_hit_at_10 = {summary['file_hit_at_10']:.4f})")
    print("    两者不同：前者是 `scoped_files[:10]` 命中，后者是终排输出 `files[:10]` 命中。")
    print()

    # --- 需求臂的口径诊断：claim 是中文，英文分词器取不到词 ---
    index = {}
    for record in rows(REQ):
        index.setdefault(record["instance_id"], record["requirements"])
    claim_only, evidence_only, both = [], [], []
    chinese_claims = 0
    total_claims = 0
    for iid in list(index)[:300]:
        for item in index[iid]:
            claim = item.get("claim") or ""
            evidence = item.get("issue_evidence") or ""
            total_claims += 1
            if any("\u4e00" <= ch <= "\u9fff" for ch in claim):
                chinese_claims += 1
            claim_only.append(len(tokenize_text(claim)))
            evidence_only.append(len(tokenize_text(evidence)))
            both.append(len(tokenize_text(claim + " " + evidence)))
    n = max(1, len(claim_only))
    print(f"需求条数 {len(claim_only)}（覆盖前 300 个 iid）；含中文的 claim："
          f"{chinese_claims}/{total_claims} = {chinese_claims / max(1, total_claims):.1%}")
    print(f"  只分词 claim          ：均值 {sum(claim_only) / n:5.1f} 词/条，"
          f"为 0 的条数 {sum(1 for x in claim_only if x == 0)}")
    print(f"  只分词 issue_evidence ：均值 {sum(evidence_only) / n:5.1f} 词/条，"
          f"为 0 的条数 {sum(1 for x in evidence_only if x == 0)}")
    print(f"  两者拼接              ：均值 {sum(both) / n:5.1f} 词/条")
    print()
    print("抽样一条：")
    sample = next(iter(index.values()))[0]
    print(f"  claim          = {sample['claim']}")
    print(f"  → 分词结果     = {tokenize_text(sample['claim'])}")
    print(f"  issue_evidence = {sample['issue_evidence']}")
    print(f"  → 分词结果     = {tokenize_text(sample['issue_evidence'])}")


if __name__ == "__main__":
    main()
