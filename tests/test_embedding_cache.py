"""验证向量缓存的持久化、命名空间和输入顺序。"""

import pytest

from src.faithful.embedding_cache import open_cache


def test_cache_reuses_only_exact_input_and_model_after_reopening(tmp_path):
    database = tmp_path / "embeddings.sqlite3"
    fetched = []

    def encode(texts):
        fetched.append(texts)
        return [[float(len(text)), -0.25] for text in texts]

    with open_cache(database, "provider/model-a") as cache:
        assert cache.embed(["b", "aa", "b"], encode) == [[1, -0.25], [2, -0.25], [1, -0.25]]
        with pytest.raises(ValueError, match="向量数量"):
            cache.embed(["ccc", "dddd"], lambda _: [[3, -0.25]])

    with open_cache(database, "provider/model-a") as cache:
        assert cache.embed(["ccc", "aa"], encode) == [[3, -0.25], [2, -0.25]]

    with open_cache(database, "provider/model-b") as cache:
        assert cache.embed(["aa"], encode) == [[2, -0.25]]

    assert fetched == [["b", "aa"], ["ccc"], ["aa"]]
