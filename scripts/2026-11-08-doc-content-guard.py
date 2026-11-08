#!/usr/bin/env python
"""文档内容守卫：改格式 / 续写活文档前后，核对「文字内容有没有丢」。

适用场景（来自一次真实事故）：
    把 `docs/design/2026-11-07-候选晋级方向研究记录.md` 的 §8 从「粗体字段标签清单式」
    改写成前半的论文式叙述，只打算动格式。改完必须证明：数字、标识符、结论措辞
    一个都没丢。靠眼睛看不可靠——第一次改写就漏掉了 11 处粗体强调。

做法：
    把文档切片后抽取三类 token，做成基线快照；改写后再抽一次，比对丢失 / 新增。
      1) 数字 token（含千分位、小数、百分比）
      2) 反引号内的标识符 / 路径
      3) 粗体正文，区分两类：
           - label   粗体后紧跟冒号（`**做了什么：**` 或 `**做了什么**：`）
                     —— 体例改写时**预期会消失**，不计入丢失
           - content 正文粗体（结论措辞、强调）
                     —— 体例改写**必须保留**；比对时忽略尾部标点差异，
                        因为惯例是句号留在粗体之外（`……**结论**。`）

用法：
    # 1. 动手前存基线（基线是一次性产物，建议放 scratch/，用完即删）
    python scripts\\2026-11-08-doc-content-guard.py baseline ^
        docs\\design\\2026-11-07-候选晋级方向研究记录.md ^
        --out scratch\\guard-baseline.json

    # 2. 改完后比对；有内容丢失则退出码 1
    python scripts\\2026-11-08-doc-content-guard.py check ^
        docs\\design\\2026-11-07-候选晋级方向研究记录.md ^
        --baseline scratch\\guard-baseline.json

    # 只比对某一节（如只看 §8 续写区）
    ... --whole section --section "## 8."

默认 `--whole section --section "## 8."`（活文档的续写区通常就是待改部分）。
用 `--whole file` 比对整篇。

限制（必须知道）：
    - 只做**集合比对**，不做位置比对；同样数量的 token 若被挪到别处，检测不出。
    - 检测不出「语义被改写但 token 恰好相同」的情况。
    - 因此它证明的是「机械层面没丢」，最终仍需人读一遍结论段落。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NUMBER = re.compile(r"\d[\d,]*\.?\d*%?")
CODE = re.compile(r"`([^`]+)`")
BOLD = re.compile(r"\*\*([^*]+)\*\*")
# 粗体尾部不计入比对的标点（惯例：句号、分号等留在粗体之外）
BOLD_TAIL_STRIP = "。；，、！？"


def slice_text(text: str, whole: str, section: str | None) -> str:
    """按 --whole 取整篇或从某标题起的一节。"""
    if whole == "file":
        return text
    if not section:
        raise SystemExit("--whole section 需要同时给 --section")
    idx = text.find(section)
    if idx < 0:
        raise SystemExit(f"找不到切分标题：{section}")
    return text[idx:]


def extract(text: str) -> dict:
    """抽取三类 token。"""
    numbers = sorted(set(NUMBER.findall(text)))
    codes = sorted(set(CODE.findall(text)))
    label, content = set(), set()
    for m in BOLD.finditer(text):
        body = m.group(1).strip()
        tail = text[m.end():m.end() + 1]
        if body.endswith(("：", ":")) or tail in ("：", ":"):
            label.add(body.rstrip("：:").strip())
        else:
            content.add(body.rstrip(BOLD_TAIL_STRIP).strip())
    return {
        "numbers": numbers,
        "codes": codes,
        "bold_content": sorted(content),
        "bold_label": sorted(label),
        "len": len(text),
    }


def do_baseline(args) -> int:
    text = Path(args.doc).read_text(encoding="utf-8")
    snap = extract(slice_text(text, args.whole, args.section))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"基线已存：{out}")
    print(f"  数字 {len(snap['numbers'])} · 标识符 {len(snap['codes'])} · "
          f"正文粗体 {len(snap['bold_content'])} · 字段标签 {len(snap['bold_label'])} · "
          f"字符数 {snap['len']}")
    return 0


def do_check(args) -> int:
    base = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    text = Path(args.doc).read_text(encoding="utf-8")
    cur = extract(slice_text(text, args.whole, args.section))

    print(f"字符数 {base['len']} -> {cur['len']}")
    ok = True
    for key, name in (("numbers", "数字"),
                      ("codes", "反引号标识符"),
                      ("bold_content", "正文粗体（结论措辞）")):
        lost = sorted(set(base[key]) - set(cur[key]))
        added = sorted(set(cur[key]) - set(base[key]))
        print(f"\n== {name} ==  基线 {len(base[key])} -> 现在 {len(cur[key])}")
        if lost:
            ok = False
            print(f"  !! 丢失 {len(lost)} 项：")
            for x in lost[:args.max_show]:
                print(f"     - {x[:120]}")
            if len(lost) > args.max_show:
                print(f"     …… 其余 {len(lost) - args.max_show} 项省略")
        if added:
            print(f"  ++ 新增 {len(added)} 项（体例改写通常允许新增，需人工确认是否为新内容）：")
            for x in added[:args.max_show]:
                print(f"     + {x[:120]}")
        if not lost and not added:
            print("  完全一致")

    print(f"\n== 字段标签（体例改写预期减少，仅供观察）==")
    print(f"  基线 {len(base['bold_label'])} -> 现在 {len(cur['bold_label'])}")

    print("\n" + ("PASS 无内容丢失" if ok else "FAIL 有内容丢失，需修回再提交"))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="文档改格式前后核对文字内容是否丢失",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("mode", choices=["baseline", "check"])
    ap.add_argument("doc", help="目标 markdown 文件")
    ap.add_argument("--out", default="scratch/doc-guard-baseline.json",
                    help="baseline 模式的输出路径（默认 scratch/doc-guard-baseline.json）")
    ap.add_argument("--baseline", default="scratch/doc-guard-baseline.json",
                    help="check 模式读取的基线路径")
    ap.add_argument("--whole", choices=["file", "section"], default="section",
                    help="比对整篇，还是只比对 --section 起的一节（默认 section）")
    ap.add_argument("--section", default="## 8.",
                    help='切分标题，如 "## 8."（默认值对应本工作区的续写区）')
    ap.add_argument("--max-show", type=int, default=40, help="每个类别最多打印多少项")
    args = ap.parse_args()

    if args.whole == "file":
        args.section = None
    return do_baseline(args) if args.mode == "baseline" else do_check(args)


if __name__ == "__main__":
    sys.exit(main())
