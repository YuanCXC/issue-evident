"""122 解码诊断：把 `invalid_rank` / `invalid_nav` 逐条摊开看是什么形态。

只读已落盘的 requests.jsonl（模型原始回复），重新构造窗口内允许集合，
打印没能解析的条目原文，判断是「不在窗口内」还是「名字写法不同」。

用法：
  python scripts/2026-11-25-s3-reponav-decode-diag.py --limit 3
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import sqlite3
import sys
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/004-full-coverage-necessity/code")]

import memguard  # noqa: E402
import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402

run_spec = importlib.util.spec_from_file_location(
    "nav122", ROOT / "scripts/2026-11-25-s3-reponav-navigation.py")
nav = importlib.util.module_from_spec(run_spec)
run_spec.loader.exec_module(nav)

SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--run", default=str(nav.OUT_DEFAULT))
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    memguard.watch(2400)

    rows_path = Path(args.run) / "rows.jsonl"
    rows = [json.loads(l) for l in rows_path.open(encoding="utf-8") if l.strip()]
    rows = rows[: args.limit]
    events = [json.loads(l) for l in (Path(args.run) / "requests.jsonl").open(encoding="utf-8")
              if l.strip()]
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}

    tally = Counter()
    samples = []
    with sqlite3.connect(P0.DB, uri=True) as conn:
        for r in rows:
            iid = r["iid"]
            r0 = prior[iid]
            files = list(dict.fromkeys(list(r0["s1_10"]) + list(r0["extra"])))
            terms, text = P0.issue_terms(iid)
            w = None
            try:
                w = P1.P1World(iid, query_mode="single")
                w.build(terms, q_text=text)
                fset = set(files)
                ordered = [f for f in w.all_functions()
                           if f["path"] in fset and not P0._is_test_path(f["path"])]
                ordered.sort(key=lambda f: (f["s0_rank"], f["path"], f["qname"]))
                allowed = {(f["path"], f["qname"]) for f in ordered}
                cards = nav.build_cards(ordered, files, terms)
                for arm in ("flat", "tree"):
                    for stage, table in ((f"{arm}:nav", cards), (f"{arm}:rank", allowed)):
                        event = [e for e in events
                                 if e["iid"] == iid and e["stage"] == stage
                                 and e["status"] == "ok"]
                        if not event:
                            continue
                        parsed = json.loads(event[-1]["text"])
                        key = "reads" if stage.endswith("nav") else "functions"
                        for value in parsed.get(key, []):
                            if not isinstance(value, dict):
                                tally[(stage, "not_a_dict")] += 1
                                continue
                            got, fixed = nav.resolve(value, table)
                            if got is not None:
                                tally[(stage, "normalized" if fixed else "literal")] += 1
                                continue
                            tally[(stage, "unresolved")] += 1
                            if len(samples) < 40:
                                samples.append({"iid": iid, "stage": stage,
                                                "value": value,
                                                "in_any_file": value.get("path") in fset})
            finally:
                if w is not None:
                    w.close()
                del w
                gc.collect()
            memguard.check(2400, iid)

    print("=== 解码形态计数 ===")
    for k, v in sorted(tally.items()):
        print(f"  {k[0]:14s} {k[1]:11s} {v}")
    print("\n=== 未解析样例 ===")
    for s in samples:
        print(f"  {s['iid'][:28]:30s} {s['stage']:14s} path={s['value'].get('path')!r} "
              f"qname={s['value'].get('qname')!r} 窗口内有该文件={s['in_any_file']}")


if __name__ == "__main__":
    main()
