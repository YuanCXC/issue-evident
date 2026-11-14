# -*- coding: utf-8 -*-
"""窗口外 96 个 gold 的可达性诊断：它们在全仓函数序里排第几？

用 int2 落盘的 candidate_keys（窗口内有序，含 s0_rank 隐含于顺序）
与 pool_floor_keys（全仓函数序前 20）无法直接得到全仓名次，
故本脚本改用零调用重建：从 experiments/009 的 P1World 重新取一次 allf，
只针对「含窗口外 gold」的 74 题，记录每个窗口外 gold 在全仓函数序的位次。

AGENTS.md §7：每轮 close / del / gc；memguard.watch；逐题落盘；每 25 题打印 RSS。
零模型调用。
"""
from __future__ import annotations

import gc
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import evaluate as E
import memguard
import pool as P0
import p1_access as P1

BASE = ROOT / "runs/locator/20261114T1530-p1-int2"
OUT = BASE / "budget-scan"
NL = chr(10)


def load_jsonl(path):
    d = {}
    for l in path.open(encoding="utf-8"):
        l = l.strip()
        if l:
            x = json.loads(l)
            if x.get("iid"):
                d[x["iid"]] = x
    return d


def main():
    # 从瓶颈分解结果取「含窗口外 gold」的题
    bt = load_jsonl(OUT / "bottleneck-per-task.jsonl")
    iids = sorted(i for i, r in bt.items() if r["D"] > 0)
    print("含窗口外 gold 的题：%d" % len(iids))

    gold = E.load_gold(P0.lite_ids())
    details = load_jsonl(BASE / "details.jsonl")
    out_path = OUT / "out-of-window-ranks.jsonl"
    out_path.write_text("", encoding="utf-8")
    fh = out_path.open("a", encoding="utf-8")
    t0 = time.time()
    rank_hist = Counter()
    n_done = 0
    try:
        for n, iid in enumerate(iids, 1):
            w = None
            try:
                targets = {tuple(t) for t in (gold[iid].get("targets") or [])}
                im = details[iid].get("interim") or {}
                win = set(im.get("window_files") or [])
                out_gold = [t for t in targets if t[0] not in win]
                terms, text = P0.issue_terms(iid)
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                allf = w.all_functions()
                # 全仓函数序里的位次（1-based）
                pos = {}
                for idx, f in enumerate(allf, 1):
                    k = (f["path"], f["qname"])
                    if k not in pos:
                        pos[k] = idx
                recs = []
                for t in out_gold:
                    r = pos.get(t)
                    recs.append({"gold": [t[0], t[1]], "global_rank": r,
                                 "n_allf": len(allf)})
                    if r is None:
                        rank_hist["not_in_allf"] += 1
                    elif r <= 20:
                        rank_hist["<=20"] += 1
                    elif r <= 50:
                        rank_hist["21-50"] += 1
                    elif r <= 100:
                        rank_hist["51-100"] += 1
                    elif r <= 200:
                        rank_hist["101-200"] += 1
                    elif r <= 500:
                        rank_hist["201-500"] += 1
                    else:
                        rank_hist[">500"] += 1
                fh.write(json.dumps({"iid": iid, "out_gold": recs}, ensure_ascii=False) + NL)
                fh.flush()
                n_done += 1
            except Exception as exc:
                print("  [error] %s: %s" % (iid, exc))
            finally:
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
                del w
                gc.collect()
            if n % 25 == 0:
                cur = memguard.check(note="out-of-window-ranks")
                print("  %3d/%d  RSS=%.0fMB  Pool._cache=%d  %.0fs"
                      % (n, len(iids), cur, len(P0.Pool._cache), time.time() - t0), flush=True)
    finally:
        fh.close()

    print("完成 %d 题，耗时 %.0fs" % (n_done, time.time() - t0))
    print("窗口外 gold 在全仓函数序的位次分布：%s" % dict(rank_hist))
    (OUT / "out-of-window-ranks.json").write_text(
        json.dumps({"n_tasks": n_done, "rank_hist": dict(rank_hist)},
                   ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    memguard.watch()
    main()
