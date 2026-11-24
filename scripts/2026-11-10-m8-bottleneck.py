
"""瓶颈定位：未读 gold 是「文件没进候选窗口」还是「文件进了但函数没被读」？

这决定了 B2 该修哪一层。
  W_file_miss   gold 的文件不在前 15 文件窗口内   -> 文件层召回问题
  W_file_hit    gold 的文件在窗口内，但函数没被读 -> 函数层排序/读预算问题
"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
import pool
import evaluate as E

CAND_F_FILES = 15


def main():
    tp = ROOT / "runs/early-probes/009-mechanism-library/20261110T045418-S2e-real100b/tasks.jsonl"
    recs = [json.loads(l) for l in tp.open(encoding="utf-8") if l.strip()]
    gold = E.load_gold(pool.lite_ids())
    file_miss = file_hit = 0
    n_task_filemiss = 0
    tasks = 0
    for rec in recs:
        iid = rec["iid"]
        read = set(rec.get("read_order") or [])
        g = gold.get(iid) or {}
        tgt = {(p, q) for (p, q) in g.get("targets", [])}
        if not tgt or not read:
            continue
        try:
            terms, text = pool.issue_terms(iid)
            P = pool.Pool(iid).build(terms)
        except Exception:
            continue
        tasks += 1
        window = set(P.s0_paths[:CAND_F_FILES])
        read_funcs = [f for f in P.functions if f["qname"] in read]
        read_keys = {(f["path"], f["qname"]) for f in read_funcs}
        missed = tgt - read_keys
        local_miss = 0
        for (path, qn) in sorted(missed):
            if path in window:
                file_hit += 1
                local_miss += 1
            else:
                file_miss += 1
        if local_miss:
            n_task_filemiss += 1
        P.close()

    tot = file_miss + file_hit
    print("tasks:", tasks, " missed gold:", tot)
    print("  文件在窗口内、函数未读 :", file_hit, "= %.1f%%" % (100*file_hit/max(1,tot)))
    print("  文件不在窗口内         :", file_miss, "= %.1f%%" % (100*file_miss/max(1,tot)))
    print("  含「窗口内未读 gold」的题:", n_task_filemiss, "/", tasks)
    dest = ROOT / "runs/early-probes/009-mechanism-library/20261110T1625-bottleneck"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(
        {"tasks": tasks, "n_missed": tot,
         "file_in_window_unread": file_hit, "file_not_in_window": file_miss,
         "tasks_with_local_miss": n_task_filemiss}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print("->", dest)


main()
