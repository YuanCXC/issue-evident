"""118 第 1 步：从 issue 确定比较对象（筛查阶段）。

遮住 gold、补丁和历史命中。只读 issue 正文，按「是否明确给出两个入口 / 两条路径，
并指出哪一路出错，且要求同一具体选项产生相同行为」做初筛。

本脚本只做关键词预筛并落盘候选清单；最终判定须人工读原文。预筛不参与计分。

用法：
  python scripts/2026-11-24-s3-equivalent-entry-screen.py
  python scripts/2026-11-24-s3-equivalent-entry-screen.py --dump-all
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"
OUT = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-screen"

# 双入口 / 一致性诉求的线索词
PAIR = [
    r"\bboth\b", r"\beither\b", r"\bthe other\b", r"\bsimilarly\b", r"\bsame\b",
    r"\bconsistent", r"\binconsistent", r"\bequivalent\b", r"\bas well\b",
    r"\balso\b", r"\btoo\b", r"\brespectively\b", r"\btwo ways?\b",
    r"\bunlike\b", r"\bwhereas\b", r"\bwhile\b.*\bbut\b",
    r"\bshould(?: also)? (?:be|have|respect)\b", r"\bdoes not\b.*\bbut\b",
]
# 「哪一路出错」的线索
WHICH = [
    r"\bonly\b", r"\bbut not\b", r"\bexcept\b", r"\binstead of\b",
    r"\bdoes not\b", r"\bdoesn't\b", r"\bfails?\b", r"\bbroken\b",
    r"\bignored?\b", r"\bnot (?:be )?(?:passed|honou?red|respected)\b",
    r"\bwhereas the other\b", r"\bthe other (?:one|way|path|call)\b",
]
# 选项 / 参数线索
OPTION = [
    r"\boption\b", r"\bargument\b", r"\bparameter\b", r"\bflag\b", r"\bkwarg",
    r"\bdefault\b", r"\bTrue\b", r"\bFalse\b", r"\bNone\b", r"\b=\s*\w+",
]
CODE = re.compile(r"```.*?```", re.S)


def score_text(text: str):
    body = CODE.sub(" ", text)
    low = body.lower()
    hits = {}
    for name, pats in (("pair", PAIR), ("which", WHICH), ("option", OPTION)):
        hits[name] = sum(1 for p in pats if re.search(p, low))
    return hits


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump-all", action="store_true")
    ap.add_argument("--min-pair", type=int, default=3)
    args = ap.parse_args()

    prior = [json.loads(l)["iid"] for l in SOURCE.open(encoding="utf-8") if l.strip()]
    rows = []
    for iid in sorted(prior):
        terms, text = P0.issue_terms(iid)
        h = score_text(text)
        rows.append({"iid": iid, "len": len(text), **h, "text": text})

    # 排序依据只用 issue 文本，不看 gold
    ranked = sorted(rows, key=lambda r: (-(r["pair"] + r["which"] + r["option"]),
                                         -r["pair"], -r["which"], r["iid"]))
    cand = [r for r in ranked if r["pair"] >= args.min_pair and r["option"] >= 1]

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "screen.jsonl").write_bytes("".join(
        json.dumps(r, ensure_ascii=False) + "\n" for r in ranked).encode("utf-8"))
    (OUT / "candidates.md").write_bytes(render(cand).encode("utf-8"))

    print(f"299 issues screened; {len(cand)} pass the keyword prefilter "
          f"(pair >= {args.min_pair}, option >= 1)")
    for r in cand[:40]:
        print(f"  {r['iid']:<40} pair={r['pair']} which={r['which']} "
              f"option={r['option']} len={r['len']}")
    if len(cand) > 40:
        print(f"  ... {len(cand) - 40} more in candidates.md")
    print(f"\nwrote {OUT.relative_to(ROOT)}")


def render(cand):
    out = ["# 118 第 1 步：issue 初筛候选", "",
           f"共 {len(cand)} 道通过关键词预筛。判定须人工读原文；本清单不参与计分。", ""]
    for r in cand:
        out.append(f"## {r['iid']}")
        out.append("")
        out.append(f"pair={r['pair']} which={r['which']} option={r['option']} "
                   f"len={r['len']}")
        out.append("")
        out.append("```text")
        out.append(r["text"].strip())
        out.append("```")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    main()
