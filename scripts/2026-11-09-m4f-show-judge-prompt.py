"""导出 M4F 判断阶段的真实提示片段，用于人工核对其可视面。

用途：核对「第 2 次模型调用到底看到了什么」——尤其是候选清单里
除 `path :: qname` 之外是否还有别的信息。

做法：monkeypatch `llm.call_json` 截获提示文本，**不发送任何请求、不消耗 token**。

用法：
    python scripts/2026-11-09-m4f-show-judge-prompt.py
    python scripts/2026-11-09-m4f-show-judge-prompt.py --iid psf__requests-1963

输出：提示总长、候选清单原文、以及与规划阶段 `_compact_symbol` 的对比。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import llm
import pool as P0
import p1_access as P1
import mechanism as M
import m4_curaloc                  # noqa: F401,E402
import m4f_curaloc_body            # noqa: F401,E402
from m4_curaloc import _compact_symbol

ENABLE = ("open_pool", "structure", "source")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iid", default="pydata__xarray-3364")
    ap.add_argument("--start", default=None,
                    help="起始符号 qname；省略时用函数序第一个")
    ap.add_argument("--n-show", type=int, default=6,
                    help="末尾展示多少个候选与 _compact_symbol 对比")
    args = ap.parse_args()

    captured = {}
    real = llm.call_json

    def fake(prompt, max_tokens=0, **kw):
        captured["prompt"] = prompt
        return None, {}

    llm.call_json = fake
    try:
        terms, text = P0.issue_terms(args.iid)
        mech = M.REGISTRY["M4F"]()
        w = P1.P1World(args.iid, enable=ENABLE)
        try:
            w.build(terms)
            allf = w.all_functions()
            files, seen = [], set()
            for f in allf:
                if f["path"] not in seen:
                    seen.add(f["path"])
                    files.append(f["path"])
                if len(files) >= mech.params["f_files"]:
                    break

            start_f = None
            if args.start:
                hits = [f for f in allf if f["qname"] == args.start]
                start_f = hits[0] if hits else None
                if start_f is None:
                    print(f"找不到符号 {args.start}")
                    return 1
            else:
                start_f = allf[0] if allf else None
            if start_f is None:
                print("空快照")
                return 1

            plan = {"start": start_f, "start_key": "S1",
                    "relation": "contain",
                    "hypothesis": "（由规划阶段生成，此处固定）"}
            mech._issue_text = text
            idx, n = {}, 0
            for path in files:
                for f in w.by_file(path)[:3]:
                    n += 1
                    idx[f"S{n}"] = f
            cands = mech.execute(w, plan, idx, budget=20)
            bodies = mech.read_evidence(w, plan, cands)
            mech.judge(w, plan, bodies, cands)

            p = captured["prompt"]
            print(f"提示总长 {len(p)} 字符")
            print(f"函数体 {len(bodies)} 个，候选 {len(cands)} 个\n")

            print("=" * 88)
            print("【判断阶段送给模型的函数体块（每块只列前 6 行）】")
            print("=" * 88)
            head = p.split("## 已读函数体")
            if len(head) > 1:
                body_part = head[1].split("## 候选（供你排序）")[0]
                # 块之间用空行分隔，但代码内部也有空行，故按 "[F<n>] path=" 切
                blocks = re.split(r"\n\n(?=\[F\d+\] path=)", body_part.strip())
                for blk in blocks:
                    lines = blk.splitlines()
                    print("\n".join(lines[:6]))
                    if len(lines) > 6:
                        print(f"  ...（本块共 {len(lines)} 行，此处只列前 6 行）")
                    print("-" * 60)

            print("\n" + "=" * 88)
            print("【判断阶段送给模型的候选清单（原文，全部）】")
            print("=" * 88)
            tail = p.split("## 候选（供你排序）")
            print(("## 候选（供你排序）" + tail[1]).rstrip())

            print("\n" + "=" * 88)
            print("【对比：规划阶段送给模型的候选描述（_compact_symbol）】")
            print("=" * 88)
            for f in cands[:args.n_show]:
                print(_compact_symbol(w, f))
        finally:
            w.close()
    finally:
        llm.call_json = real
    return 0


if __name__ == "__main__":
    sys.exit(main())
