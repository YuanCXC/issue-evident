"""L3 索引层的纯函数测试（不建池）。"""
from __future__ import annotations

import pytest

from src.index.file_index import is_test_path
from src.index.multiquery import (split_queries, title_of, LEVEL_SECTION,
                                  LEVEL_FULL, rrf_lexi)


@pytest.mark.pure
@pytest.mark.parametrize("path,expected", [
    ("tests/test_x.py", True),
    ("test/foo.py", True),
    ("a/tests/b/c.py", True),
    ("a/testing/x.py", True),
    ("conftest.py", True),
    ("a/conftest_something.py", True),
    ("src/module_test.py", True),
    ("test_module.py", True),
    ("test.py", True),
    ("astropy/wcs/wcs.py", False),
    ("src/_pytest/config/__init__.py", False),
    ("lib/testing_utils.py", False),
    ("contest.py", False),
    ("latest.py", False),
])
def test_is_test_path(path, expected):
    assert is_test_path(path) is expected


@pytest.mark.pure
def test_title_of():
    assert title_of("# Bug in parser\n\nmore") == "# Bug in parser"
    assert title_of("\n\n  Title here") == "Title here"
    assert title_of("") == ""


@pytest.mark.pure
def test_split_queries_section_level():
    text = "# Title line\n\nIntro paragraph about the bug.\n\n## Section A\n\nContent A.\n"
    subs = split_queries(text, level=LEVEL_SECTION)
    kinds = [k for k, _ in subs]
    assert "title" in kinds
    assert "section" in kinds
    assert "code" not in kinds


@pytest.mark.pure
def test_split_queries_full_level_adds_code():
    text = "# T\n\ntext\n\n" + chr(96) * 3 + "python\nx = 1\n" + chr(96) * 3 + "\n"
    subs = split_queries(text, level=LEVEL_FULL)
    kinds = [k for k, _ in subs]
    assert "code" in kinds


@pytest.mark.pure
def test_split_queries_no_dedup():
    """不去重是刻意的：去重等于改 RRF 权重。"""
    text = "## Same\n\nalpha beta\n\n## Same\n\nalpha beta\n"
    subs = split_queries(text, level=LEVEL_SECTION)
    assert len(subs) >= 2


@pytest.mark.pure
def test_split_queries_rejects_bad_level():
    with pytest.raises(ValueError):
        split_queries("x", level="nope")


@pytest.mark.pure
def test_rrf_lexi_ties_break_by_key():
    """平局按 key 字典序。这与文件层的 rrf 不同，两者都被历史读数锚定。"""
    out = rrf_lexi([["b", "a"], ["a", "b"]], k=60, top=10)
    assert out == ["a", "b"]


@pytest.mark.pure
def test_rrf_lexi_respects_top():
    out = rrf_lexi([["a", "b", "c"]], k=60, top=2)
    assert out == ["a", "b"]
