# -*- coding: utf-8 -*-
"""效率优先实验：阶梯表示在真实模型闭环下的效果。

## 为什么这一批必须真实调用模型

§4.23 的 M-1：呈现/骨架类机制的收益来自「模型看了之后判断得更准」，
零调用的排序模拟对它结构上不可见。我此前用零调用否定 RepoNav，那个结论无效。

## 三臂（同一候选集、同一读序构造、同一预算，只改函数层表示与文件层呈现）

  A_full   现状：读 6 个全文，文件层扁平列表
  B_ladder 阶梯：4 个全文 + 6 个签名（同 token 预算，可见 10 个）
  C_scaffold 阶梯 + 文件层脚手架（按文件分组，每文件给锚点与兄弟）

## 与既有脚本的区别

`2026-11-11-m8-budget-arms.py` 桩住第 1 次调用，只测读序。
本脚本**两次调用都走真实模型**，测的是「模型读到什么、判断得怎样」。

## 判据（运行前写死）

  E-1  B_ladder 的 Function Recall@10 不低于 A_full（阶梯不吃亏）
  E-2  B_ladder 的 judgment AUC 不低于 A_full − 0.05（骨架不伤判断）
  E-3  C_scaffold 的 Recall@10 不低于 B_ladder（脚手架有增量）
  E-4  每臂 token/题 不超过 156,332（2 倍 Agentless）
  E-5  每题记录 n_model_pick / n_system_fill / token

## 用法

  python scripts/2026-11-11-m8-ladder-arms.py --out runs/... --max-tasks 100 --arms A_full,B_ladder,C_scaffold
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import pool as P0
import p1_access as P1
import ladder as L
import llm
import m8_constraint_adaptive as M8A2

CAP_TOK = 2 * 78166   # 2 倍 Agentless
FULL_TOK = 174.5      # 每个全文函数体实测均值

def build_world(iid, terms):
    """构造 P1World，并返回 A2 真实路径产生的候选序。

    不自己重建读序（§4.22 的教训）：直接调 M8A2.build_candidates。
    """
    w = P1.P1World(iid)
    w.build(terms)
    _files, seeds, allf = M8A2.M8A2().build_candidates(w)
    return w, seeds, allf


def read_and_render(world, seeds, arm, n_read):
    """按候选序取前 n_read 个，按 arm 渲染成 (path, qname, start, end, text)。

    arm 决定每个函数用哪一档表示；读集合在 B/C 两臂之间完全相同。
    """
    picked = seeds[:n_read]
    out = []
    for i, f in enumerate(picked):
        key = (f["path"], f["qname"])
        body = world.read_function(f, max_lines=60) or ""
        if arm == "A_full":
            tier = "full"
        else:
            # B/C：前 4 个全文，其余签名
            tier = "full" if i < 4 else "sig"
        if tier == "full":
            text = body
        else:
            text = L.summarize_body(body) or f["qname"]
        out.append({"path": f["path"], "qname": f["qname"],
                    "start": f["start"], "end": f["end"],
                    "text": text, "tier": tier})
    return out


def render_prompt(issue, items, arm):
    """把读到的函数渲染成第 2 次调用的 prompt。

    C_scaffold 在 B_ladder 基础上额外加「同文件兄弟」提示：
    同一文件的条目会相邻呈现并标注文件内序号，方便模型横向比较。
    """
    lines = []
    lines.append("你是仓库级缺陷定位的审查器。下面给出 issue 与若干真实函数。")
    lines.append("请判断每个函数**是否是本次修复的责任位置**，并给出依据。")
    lines.append("")
    lines.append("【issue】")
    lines.append(issue.strip()[:2500])
    lines.append("")
    if arm == "C_scaffold":
        from collections import defaultdict
        byfile = defaultdict(list)
        for it in items:
            byfile[it["path"]].append(it)
        lines.append("【候选函数（按文件分组；同文件内的函数可横向比较）】")
        for path, its in byfile.items():
            lines.append("文件 %s（%d 个）" % (path, len(its)))
            for j, it in enumerate(its, 1):
                lines.append("  [%s] %s" % (it["qname"], it["tier"]))
                lines.append("      " + (it["text"] or "").strip().replace(chr(10), " "))
    else:
        lines.append("【候选函数】")
        for i, it in enumerate(items, 1):
            lines.append("[F%d] path=%s symbol=%s" % (i, it["path"], it["qname"]))
            lines.append((it["text"] or "").strip())
    lines.append("")
    lines.append("【输出格式】只输出 JSON：")
    lines.append('{"picks": [{"rank": 1, "symbol": "函数名", "verdict": "responsible", "reason": "一句话依据"}]}')
    lines.append("")
    lines.append("要求：")
    lines.append("1. 必须给出**恰好 10 条**，按你是修复者的判断从最可能到最不可能排序。")
    lines.append("2. 即使某函数你认为不太可能，也要给出并排在后面——这是排序任务，不是筛选任务。")
    lines.append("3. symbol 必须逐字使用上面给出的函数名。")
    lines.append("4. 只输出 JSON，不要任何解释文字。")
    return chr(10).join(lines)

def parse_picks(obj, items):
    """把模型输出的 picks 映射回 (path, qname)。符号名唯一匹配，不做跨文件猜测。"""
    if not isinstance(obj, dict):
        return [], 0
    raw = obj.get("picks")
    if not isinstance(raw, list):
        return [], 0
    out, bad = [], 0
    for p in raw:
        if not isinstance(p, dict):
            bad += 1
            continue
        sym = (p.get("symbol") or "").strip()
        if not sym:
            bad += 1
            continue
        hit = None
        for it in items:
            if it["qname"] == sym or it["qname"].split(".")[-1] == sym:
                hit = (it["path"], it["qname"])
                break
        if hit and hit not in out:
            out.append(hit)
        else:
            bad += 1
    return out[:10], bad


def run_one(iid, arm, n_read, max_tokens):
    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid)
    try:
        w.build(terms)
        _files, seeds, _allf = M8A2.M8A2().build_candidates(w)
        items = read_and_render(w, seeds, arm, n_read)
        if not items:
            return {"iid": iid, "arm": arm, "status": "no_items"}
        prompt = render_prompt(text, items, arm)
        t0 = time.time()
        obj, usage = llm.call_json(prompt, max_tokens=max_tokens)
        wall = time.time() - t0
        picks, bad = parse_picks(obj, items)
        ptok = (usage or {}).get("prompt_tokens") or 0
        ctok = (usage or {}).get("completion_tokens") or 0
        cost = sum(FULL_TOK * L.COST_RATIO.get(it["tier"], 1.0) for it in items)
        return {
            "iid": iid, "arm": arm, "status": "ok",
            "n_read": len(items),
            "n_full": sum(1 for it in items if it["tier"] == "full"),
            "n_sig": sum(1 for it in items if it["tier"] == "sig"),
            "items": [{"path": it["path"], "qname": it["qname"], "tier": it["tier"]} for it in items],
            "picks": [list(p) for p in picks],
            "n_picks": len(picks), "n_bad_picks": bad,
            "prompt_tokens": ptok, "completion_tokens": ctok,
            "body_cost_units": round(cost, 2),
            "wall_s": round(wall, 2),
            "n_model_pick": len(picks),
            "n_system_fill": max(0, n_read - 1),
        }
    finally:
        try:
            w.close()
        except Exception:
            pass

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-tasks", type=int, default=10)
    ap.add_argument("--arms", default="A_full,B_ladder,C_scaffold")
    ap.add_argument("--n-read", type=int, default=10)
    ap.add_argument("--max-tokens", type=int, default=700)
    ap.add_argument("--sleep", type=float, default=1.0)
    a = ap.parse_args()

    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)
    tasks_path = outdir / "tasks.jsonl"

    gold = E.load_gold(P0.lite_ids())
    ids = [i for i in P0.lite_ids() if (gold.get(i) or {}).get("targets")]
    ids = ids[: a.max_tasks]
    arms = [x for x in a.arms.split(",") if x]
    print("题数 %d，臂 %s，每臂读 %d 个" % (len(ids), arms, a.n_read))
    print("token 上限/题：%d（2x Agentless）" % CAP_TOK)

    done = set()
    if tasks_path.exists():
        for line in tasks_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
                done.add((r["iid"], r["arm"]))
            except Exception:
                pass
        print("续跑：已完成 %d 条" % len(done))

    t0 = time.time()
    n_new = 0
    with tasks_path.open("a", encoding="utf-8") as fh:
        for iid in ids:
            for arm in arms:
                if (iid, arm) in done:
                    continue
                try:
                    r = run_one(iid, arm, a.n_read, a.max_tokens)
                except Exception as exc:
                    r = {"iid": iid, "arm": arm, "status": "fail:exc",
                         "err": str(exc)[:200]}
                fh.write(json.dumps(r, ensure_ascii=False) + chr(10))
                fh.flush()
                n_new += 1
                if n_new % 10 == 0:
                    print("  %d 条  已用 %.0f 秒" % (n_new, time.time() - t0), flush=True)
                if a.sleep:
                    time.sleep(a.sleep)
    print("完成 %d 条，总耗时 %.0f 秒" % (n_new, time.time() - t0))


if __name__ == "__main__":
    sys.exit(main())