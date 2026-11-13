"""L1 分词逐位一致性测试。

判据：对一组覆盖各类边界情况的输入，src.ir.tokenize_text 与
coverage004.tokenize_text 输出**完全相同**（逐元素相等，不是集合相等）。

这组输入必须覆盖：
  - 驼峰（getHTTPResponse）
  - 下划线（get_http_response）
  - 全大写（HTTP）
  - 数字（base64, sha256）
  - 停用词（the, and）
  - 长度 1 的片段（应被丢弃）
  - 中文（应被丢弃：正则只匹配 ASCII 标识符）
  - 空串与纯空白
"""
from __future__ import annotations

import pytest

from src.ir import tokenize_text, tokenize_lines, slice_tokens

CASES = [
    "",
    "   ",
    "a",
    "getHTTPResponse",
    "get_http_response",
    "HTTPResponse",
    "HTTP",
    "base64_encode",
    "sha256sum",
    "the and of to",
    "is_valid_x",
    "self._private_method",
    "__init__",
    "x",
    "问题定位",
    "mixed 中文 and English",
    "load_data_from_CSVFile",
    "a_b_c_d_e",
    "TestA",
    "test_foo_bar",
    "JSONEncoder.default",
    "np.array([1,2,3])",
    "def foo(bar, baz=1): return bar",
    "CamelCaseHTTP2Response",
    "___",
    "1_2_3",
]


@pytest.mark.pure
@pytest.mark.parametrize("text", CASES)
def test_tokenize_matches_legacy(text, legacy):
    """逐元素相等。顺序、重复次数都必须一致——BM25 依赖词频。"""
    cov = legacy.import_module("coverage004")
    mine = tokenize_text(text)
    theirs = cov.tokenize_text(text)
    assert mine == theirs, "分词不一致：%r -> %r vs %r" % (text, mine, theirs)


@pytest.mark.pure
def test_tokenize_lines_matches_legacy(legacy):
    """逐行分词同样逐位比对，行号也必须一致。"""
    cov = legacy.import_module("coverage004")
    src = (
        "import os\n"
        "\n"
        "def computeMetrics(data_frame, topK=10):\n"
        "    totalCount = len(data_frame)\n"
        "    return totalCount / topK\n"
    )
    assert tokenize_lines(src) == cov.tokenize_lines(src)


@pytest.mark.pure
def test_slice_tokens_matches_legacy(legacy):
    cov = legacy.import_module("coverage004")
    src = "alpha beta\ngamma delta\nepsilon zeta\n"
    rows = tokenize_lines(src)
    for s, e in [(1, 1), (1, 2), (2, 3), (1, 3), (2, 2), (3, 3), (0, 99)]:
        assert slice_tokens(rows, s, e) == cov.slice_tokens(rows, s, e), (s, e)


@pytest.mark.pure
def test_tokenize_is_order_preserving():
    """重复词必须保留重复，否则词频统计全错。"""
    toks = tokenize_text("value value value")
    assert toks == ["value", "value", "value"]


@pytest.mark.pure
def test_stopwords_removed():
    assert tokenize_text("the and of") == []
    assert "the" not in tokenize_text("the parser")
    assert "parser" in tokenize_text("the parser")
