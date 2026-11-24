"""118 第 1 步加强筛查：从 issue 里抽「成对出现的代码标识符」。

比关键词更贴题的做法是：issue 里必须点名**两个**可执行入口（函数 / 方法调用形态），
并且带一致性诉求。本脚本抽出所有形如 `foo()`、`bar.baz()`、``x`` 的标识符，
保留同一 issue 内出现 2 个以上不同名的，再配一致性线索词打分。

只读 issue 正文，不看 gold、补丁、历史命中。

用法：
  python scripts/2026-11-24-s3-equivalent-entry-pairs.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402

SCREEN = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-screen/screen.jsonl"
OUT = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-screen"

# 调用形态：foo()、foo(arg)、a.b.c()
CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\(")
# 反引号内标识符
TICK = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]{2,})`")
# 一致性 / 差异诉求
CONSIST = re.compile(
    r"\b(?:both|either|same|consistent|inconsistent|equivalent|unlike|whereas|"
    r"the other|also|too|respectively|should (?:also )?(?:be|have|respect|honou?r))\b",
    re.I)
BROKEN = re.compile(
    r"\b(?:only|but not|except|instead of|does not|doesn't|fails?|broken|ignored?|"
    r"not (?:being )?(?:passed|honou?red|respected|used))\b", re.I)

STOP_NAMES = {"self", "cls", "None", "True", "False", "print", "len", "str", "int",
              "list", "dict", "set", "tuple", "isinstance", "super", "range", "open"}


def names_in(text):
    out = []
    for m in CALL.finditer(text):
        n = m.group(1)
        if n.split(".")[0] in STOP_NAMES or n in STOP_NAMES:
            continue
        out.append(n)
    for m in TICK.finditer(text):
        n = m.group(1)
        if "." in n or "_" in n or n.islower():
            if n.split(".")[0] not in STOP_NAMES:
                out.append(n)
    seen, uniq = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def main():
    rows = [json.loads(l) for l in SCREEN.open(encoding="utf-8") if l.strip()]
    scored = []
    for r in rows:
        text = r["text"]
        nms = names_in(text)
        pairs = [(a, b) for i, a in enumerate(nms) for b in nms[i + 1:]]
        # 只保留「短名互为后缀」以外的独立名字对
        if len(nms) < 2:
            continue
        cons = len(CONSIST.findall(text))
        broke = len(BROKEN.findall(text))
        scored.append({
            "iid": r["iid"], "n_names": len(nms), "names": nms[:12],
            "n_pairs": len(pairs), "consist": cons, "broken": broke,
            "score": cons * 2 + broke + min(len(nms), 6),
        })
    scored.sort(key=lambda x: (-x["score"], -x["consist"], x["iid"]))

    (OUT / "pairs.jsonl").write_bytes("".join(
        json.dumps(s, ensure_ascii=False) + "\n" for s in scored).encode("utf-8"))

    print(f"{len(scored)} issues mention 2+ callable names")
    print(f"{'iid':<42} names consist broken score")
    for s in scored[:35]:
        print(f"{s['iid']:<42} {s['n_names']:>5} {s['consist']:>7} {s['broken']:>6} "
              f"{s['score']:>5}  {', '.join(s['names'][:4])}")
    print(f"\nwrote {OUT.relative_to(ROOT)}/pairs.jsonl")


if __name__ == "__main__":
    main()
