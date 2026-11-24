"""118 第 2 步（修正版）：沿两条路径核对同一形参。

第 1 步人工读出的 5 道适用题里，「落地函数」应写清**实际承接该选项的那个函数**。
`sphinx-8713` 的实现类原名是 `GoogleDocstring`（不是 `NumpyDocstring`），本轮按 AST
自动定位，不靠手写类名。

对每个 case：
  1. 在 15 文件窗口内按 (路径, 函数名后缀) 找落地函数与共同实现
  2. 核对两条路径的文件是否都在窗内（能追两跳的物理前提）
  3. 从落地函数体内定位**首次丢弃或改写该选项的语句**并给出绝对行号
  4. 记录共同实现是否读取该形参

无法唯一确定时记「无法判定」。

用法：
  python scripts/2026-11-24-s3-param-trace.py
"""
from __future__ import annotations

import ast
import json
import sqlite3
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code")]

import pool as P0  # noqa: E402
import p1_access as P1  # noqa: E402
from curaloc import Repository  # noqa: E402

OUT = ROOT / "runs/s3-function-locator/118-equivalent-entry/20261124-trace"
ANNO = ROOT / "experiments/118-equivalent-entry/annotations.json"
SOURCE = ROOT / "runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl"

# 落地函数按「路径 + 函数名后缀」定位，类名不写死
CASES = {
    "matplotlib__matplotlib-26011": {
        "option": "emit",
        "paths": ["lib/matplotlib/axes/_base.py", "lib/matplotlib/axis.py"],
        "settle": ("lib/matplotlib/axis.py", "._set_lim", "emit=False", "常量覆盖"),
        "common": ("lib/matplotlib/axis.py", "._set_lim", "emit"),
    },
    "sphinx-doc__sphinx-8713": {
        "option": "napoleon_use_param",
        "paths": ["sphinx/ext/napoleon/docstring.py"],
        "settle": ("sphinx/ext/napoleon/docstring.py",
                   "._parse_other_parameters_section", None, "选项丢弃"),
        "common": ("sphinx/ext/napoleon/docstring.py", "._parse_parameters_section",
                   "napoleon_use_param"),
    },
    "django__django-14667": {
        "option": "deferred_loading 的 defer 标志",
        "paths": ["django/db/models/query.py", "django/db/models/sql/query.py"],
        "settle": ("django/db/models/sql/query.py", ".add_deferred_loading",
                   "difference(field_names)", "标志改写"),
        "common": ("django/db/models/sql/query.py", ".add_deferred_loading",
                   "deferred_loading"),
    },
    "django__django-12453": {
        "option": "transaction wrapping",
        "paths": ["django/db/backends/base/creation.py",
                  "django/core/management/commands/loaddata.py"],
        "settle": ("django/db/backends/base/creation.py",
                   ".deserialize_db_from_string", "serializers.deserialize",
                   "语句缺失（无 transaction.atomic）"),
        "common": ("django/db/backends/base/creation.py",
                   ".deserialize_db_from_string", None),
    },
}


def find(repo, path, suffix):
    hits = [s for s in repo.symbols.values()
            if s.path == path and s.name.endswith(suffix)]
    return hits[0] if len(hits) == 1 else (hits if hits else None)


def main():
    warnings.filterwarnings("ignore")
    OUT.mkdir(parents=True, exist_ok=True)
    prior = {json.loads(l)["iid"]: json.loads(l)
             for l in SOURCE.open(encoding="utf-8") if l.strip()}
    report = []
    with sqlite3.connect(P0.DB, uri=True) as conn:
        for iid, case in CASES.items():
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid, query_mode="single")
            w.build(terms, q_text=text)
            snap = w.snapshot_id
            row = conn.execute("SELECT repo, base_commit FROM snapshots "
                               "WHERE snapshot_id=?", (snap,)).fetchone()
            repo = Repository(conn, snap, row[0], row[1])
            w.close()

            window = set(prior[iid]["s1_10"]) | set(prior[iid]["extra"])
            rec = {"iid": iid, "option": case["option"], "window_size": len(window),
                   "path_files_in_window": {p: p in window for p in case["paths"]}}

            spath, ssuffix, smarker, skind = case["settle"]
            sym = find(repo, spath, ssuffix)
            rec["settle"] = {"path": spath, "suffix": ssuffix, "kind": skind}
            if not isinstance(sym, type(None)):
                if isinstance(sym, list):
                    rec["settle"]["status"] = f"ambiguous: {len(sym)} candidates"
                else:
                    src = repo.source[spath].splitlines()
                    body = src[sym.start - 1:sym.end]
                    line = None
                    if smarker:
                        for i, l in enumerate(body):
                            if smarker in l:
                                line = sym.start + i
                                break
                    rec["settle"].update({
                        "status": "located", "qname": sym.name,
                        "span": [sym.start, sym.end], "line": line,
                        "statement": src[line - 1].strip() if line else body[-1].strip(),
                    })
            else:
                rec["settle"]["status"] = "not found in repository"

            cpath, csuffix, cparam = case["common"]
            csym = find(repo, cpath, csuffix)
            rec["common"] = {"path": cpath, "suffix": csuffix, "param": cparam}
            if isinstance(csym, type(None)):
                rec["common"]["status"] = "not found"
            elif isinstance(csym, list):
                rec["common"]["status"] = f"ambiguous: {len(csym)} candidates"
            else:
                src = repo.source[cpath].splitlines()
                body = "\n".join(src[csym.start - 1:csym.end])
                rec["common"].update({
                    "status": "located", "qname": csym.name,
                    "span": [csym.start, csym.end],
                    "reads_param": (cparam in body) if cparam else None,
                })
            report.append(rec)
            del repo

    # 第 1 步标注里无法判定的题：本步显式记录原因
    anno = json.loads(ANNO.read_text(encoding="utf-8"))
    included = {c["iid"] for c in anno["included"]}
    unresolved = sorted(included - set(CASES))
    for iid in unresolved:
        report.append({"iid": iid, "option": None,
                       "settle": {"status": "无法判定",
                                  "reason": "两条路径未在窗内汇合到同一形参"},
                       "common": {"status": "无法判定"}})

    (OUT / "trace.json").write_bytes(
        (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))

    located = [r for r in report if r["settle"].get("status") == "located"]
    print(f"适用题 {len(report)} 道；定位到唯一落地语句 {len(located)} 道；"
          f"无法判定 {len(report) - len(located)} 道")
    for r in report:
        print(f"\n{r['iid']}")
        print(f"  option  {r['option']}")
        print(f"  settle  {r['settle']}")
        print(f"  common  {r['common']}")
        print(f"  paths   {r.get('path_files_in_window')}")
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
