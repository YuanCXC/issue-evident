# -*- coding: utf-8 -*-
"""回归：改动后的 single 模式必须与 git HEAD 版本逐位相同。

为什么需要这个：集成脚本里的 V-1 只断言 s0_rank 是 1..N 连续——
那是构造性成立的（enumerate 从 1 开始），证明不了任何事。
真正的退化证明只能是「拿旧代码跑一遍，逐位比对」。
"""
import sys, subprocess, json, importlib.util
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

# 把 HEAD 版 pool.py 取到临时目录，作为对照实现
olddir = ROOT / "scratch/oldpool"
olddir.mkdir(parents=True, exist_ok=True)
old_src = subprocess.run(
    ["git", "show", "HEAD:experiments/009-mechanism-library/code/pool.py"],
    cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
(olddir / "pool_old.py").write_text(old_src, encoding="utf-8")
print("HEAD 版 pool.py 取出 %d 字符" % len(old_src))

import pool as PNEW

# 载入旧版（它内部用 SourceFileLoader 找 coverage004，路径基于 __file__，需改 ROOT）
src = old_src.replace(
    'ROOT = Path(__file__).resolve().parents[3]',
    'ROOT = Path(r"%s")' % ROOT)
(olddir / "pool_old.py").write_text(src, encoding="utf-8")
spec = importlib.util.spec_from_file_location("pool_old", olddir / "pool_old.py")
POLD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(POLD)

IIDS = ["astropy__astropy-12907", "django__django-11099", "sympy__sympy-20590",
        "matplotlib__matplotlib-22711", "pytest-dev__pytest-7432",
        "scikit-learn__scikit-learn-10297", "sphinx-doc__sphinx-8721"]

ok = bad = 0
for iid in IIDS:
    terms, text = PNEW.issue_terms(iid)
    a = PNEW.Pool(iid); a.build(terms)
    b = POLD.Pool(iid); b.build(terms)
    fa = [(f["path"], f["qname"], f["s0_rank"], f["in_file_rank"])
          for f in a.functions]
    fb = [(f["path"], f["qname"], f["s0_rank"], f["in_file_rank"])
          for f in b.functions]
    sa = a.s0_paths; sb = b.s0_paths
    same = (fa == fb) and (sa == sb)
    if same:
        ok += 1
        print("  OK   %-42s 函数 %d 个，文件 %d 个" % (iid, len(fa), len(sa)))
    else:
        bad += 1
        print("  DIFF %-42s" % iid)
        if sa != sb:
            print("     s0_paths 不同，首个不同位置",
                  next((i for i,(x,y) in enumerate(zip(sa,sb)) if x!=y), None))
        if fa != fb:
            i = next((j for j,(x,y) in enumerate(zip(fa,fb)) if x!=y), None)
            print("     functions 首个不同位置", i)
            if i is not None:
                print("       新:", fa[i]); print("       旧:", fb[i])
    a.close(); b.close()
    PNEW.Pool._cache.clear(); POLD.Pool._cache.clear()

print()
print("逐位相同 %d / 不同 %d" % (ok, bad))
sys.exit(0 if bad == 0 else 1)
