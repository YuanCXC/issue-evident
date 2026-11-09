"""数据库结构边探查：P1 底座到底能拿到哪些关系。

回答三个问题（只读，不改数据）：

1. 数据库里有没有独立的边表？（结论：**没有**）
2. `file_versions.payload.imports` 能否作为文件级 import 边？（结论：可以）
3. 有没有**调用边**（caller/callee）？（结论：**没有**）

第 3 条是 P1 底座最重要的限制：依赖调用图的论文机制（Rivet 的 Utility Linking
一路、CoSIL 的调用图搜索）在 P1 下**无法忠实复现**，只能定级 F2。
这条限制已写进 `mechanism.py` 的 `STAGE_MAP` 各项 `dropped` 字段，
以及 `p1_access.py` 的 `NOT_AVAILABLE`。

实测数据（2026-11-09，抽样 3 个 repo 各 3000 文件）：
  django/django          2035/2755 文件有 imports，共 10,676 条
  sympy/sympy            1210/1300 文件有 imports，共 11,569 条
  scikit-learn/sklearn     717/747 文件有 imports，共  7,231 条

用法
----
    python scripts/2026-11-09-db-edge-probe.py
"""
import json
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(".").resolve()
DB = f"file:{ROOT}/data/原始数据/repository_runtime_benchmark.sqlite3?mode=ro&immutable=1"
con = sqlite3.connect(DB, uri=True)
cur = con.cursor()

sid = cur.execute(
    "SELECT snapshot_id FROM snapshots WHERE repo='django/django' LIMIT 1").fetchone()[0]
print(f"快照 {sid}\n")

print("=== imports 字段结构（抽样 12 个文件）===")
rows = cur.execute(
    "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
    "JOIN file_versions f ON f.file_version_id=m.file_version_id "
    "WHERE m.snapshot_id=? AND m.path LIKE '%.py' LIMIT 400", (sid,)).fetchall()
n_nonempty = 0
kinds = Counter()
sample_shown = 0
for path, pj in rows:
    d = json.loads(pj)
    imp = d.get("imports")
    if imp:
        n_nonempty += 1
        if isinstance(imp, list) and imp and isinstance(imp[0], dict):
            kinds[tuple(sorted(imp[0].keys()))] += 1
        else:
            kinds[(type(imp).__name__,)] += 1
        if sample_shown < 6:
            print(f"  {path}")
            print(f"    {json.dumps(imp, ensure_ascii=False)[:400]}")
            sample_shown += 1
print(f"\n  抽样 {len(rows)} 文件，imports 非空 {n_nonempty}")
print(f"  元素结构分布: {dict(kinds)}")

print("\n=== extraction / attributes 字段 ===")
d = json.loads(rows[0][1])
for k in ("extraction", "attributes", "language", "line_count"):
    print(f"  {k}: {json.dumps(d.get(k), ensure_ascii=False)[:250]}")

print("\n=== 全库 imports 覆盖率（抽样 3000 文件跨 3 repo）===")
for repo in ("django/django", "sympy/sympy", "scikit-learn/scikit-learn"):
    s = cur.execute("SELECT snapshot_id FROM snapshots WHERE repo=? LIMIT 1",
                    (repo,)).fetchone()[0]
    tot = ne = 0
    nimp = 0
    for pj, in cur.execute(
            "SELECT f.payload_json FROM snapshot_file_memberships m "
            "JOIN file_versions f ON f.file_version_id=m.file_version_id "
            "WHERE m.snapshot_id=? AND m.path LIKE '%.py' LIMIT 3000", (s,)):
        tot += 1
        imp = json.loads(pj).get("imports")
        if imp:
            ne += 1
            nimp += len(imp) if isinstance(imp, list) else 1
    print(f"  {repo}: {ne}/{tot} 文件有 imports，共 {nimp} 条")

con.close()
