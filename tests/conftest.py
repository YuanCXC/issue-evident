"""pytest 公共夹具。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COV004 = ROOT / "experiments" / "004-full-coverage-necessity" / "code"
"""逐位比对基准所在的目录。

为什么是 004 而不是 009：tokenize_text / BM25 / rrf 这三个原语在
experiments/004-full-coverage-necessity/code/coverage004.py 里，
009 的 pool.py 是用 SourceFileLoader 从那里载进来的。
比对必须对着**最初的定义**，不是对着二传手的引用。
"""


@pytest.fixture(scope="session")
def legacy():
    """把旧实现 import 进来，供逐位比对。

    只在测试里用。生产代码**不得**依赖 experiments/——
    实验目录随时可能被清理，而 src 必须独立可用。
    测试若发现旧实现缺失，应 skip 而不是 failure：
    那说明实验目录已归档，不是本系统出错。
    """
    if not (COV004 / "coverage004.py").exists():
        pytest.skip("experiments/004 已归档，跳过逐位比对")
    if str(COV004) not in sys.path:
        sys.path.insert(0, str(COV004))
    return importlib
