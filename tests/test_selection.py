"""L5 候选构造的纯函数测试。

这里只测**排序键与开关的组合**，不建池、不读数据。
需要真实仓库的验证走 cli/verify.py 的 2x2 复现。
"""
from __future__ import annotations

import pytest

from src.selection.read_order import (order_block, order_global, build_order,
                                      order_stats, compare_orders)
from src.selection.window import window_w2, window_w1
from src.selection.candidates import build_candidates
from src.index.file_index import is_test_path


class F:
    """最小的函数记录替身。字段与 FunctionRecord 一致。"""

    def __init__(self, path, qname, s0_rank):
        self.path = path
        self.qname = qname
        self.s0_rank = s0_rank

    def key(self):
        return (self.path, self.qname)

    def __repr__(self):
        return "F(%s,%s,%d)" % (self.path, self.qname, self.s0_rank)


def make_funcs():
    """构造一个能暴露「块序 vs 全局序」差异的小仓库。

    a.py 有 5 个函数，其中 4 个排得很前；b.py 只有 1 个但排第 2。
    块序会把 a.py 全读完才轮到 b.py；全局序会先读 b.py 那个。
    这正是 62.5% 单文件饱和的缩影。
    """
    return [
        F("a.py", "f1", 1),
        F("b.py", "g1", 2),
        F("a.py", "f2", 3),
        F("a.py", "f3", 4),
        F("a.py", "f4", 5),
        F("tests/test_b.py", "t1", 6),
        F("a.py", "f5", 7),
    ]


WINDOW = ["a.py", "b.py", "tests/test_b.py"]


@pytest.mark.pure
def test_order_block_groups_by_file():
    out = order_block(make_funcs(), WINDOW, exclude_tests=False)
    paths = [f.path for f in out]
    assert paths == ["a.py", "a.py", "a.py", "a.py", "a.py", "b.py", "tests/test_b.py"]


@pytest.mark.pure
def test_order_global_follows_s0_rank():
    out = order_global(make_funcs(), WINDOW, exclude_tests=False)
    ranks = [f.s0_rank for f in out]
    assert ranks == sorted(ranks), "全局序必须按 s0_rank 单调"
    assert out[0].key() == ("a.py", "f1")
    assert out[1].key() == ("b.py", "g1"), "b.py 的 g1 应排第 2，不被文件边界压后"


@pytest.mark.pure
def test_block_vs_global_first_k_differs():
    """核心断言：块序的前 3 个只覆盖 1 个文件，全局序覆盖 2 个。"""
    b = order_block(make_funcs(), WINDOW, exclude_tests=False)[:3]
    g = order_global(make_funcs(), WINDOW, exclude_tests=False)[:3]
    assert len({f.path for f in b}) == 1
    assert len({f.path for f in g}) == 2


@pytest.mark.pure
def test_exclude_tests_removes_test_funcs():
    for fn in (order_block, order_global):
        out = fn(make_funcs(), WINDOW, exclude_tests=True)
        assert all(not is_test_path(f.path) for f in out), fn.__name__
        assert len(out) == 6


@pytest.mark.pure
def test_two_switches_are_independent():
    """排序开关与剔测试开关必须正交：四种组合都应可构造且互不相同。"""
    stats = compare_orders(make_funcs(), WINDOW, k=3)
    assert set(stats) == {"block_noexcl", "block_excl",
                          "global_noexcl", "global_excl"}
    assert stats["block_noexcl"]["n_total"] == 7
    assert stats["block_excl"]["n_total"] == 6
    assert stats["global_noexcl"]["n_files"] == 2
    assert stats["block_noexcl"]["n_files"] == 1
    assert stats["global_excl"]["n_test"] == 0
    # 块序下测试文件排在窗口末尾，故 k=3 的头部没有测试函数；
    # 看全量时才出现。这点本身也是块序缺陷的一部分：测试函数不是被排除，
    # 只是碰巧被排在后面——换个仓库快照就会跑到前面去。
    assert stats["block_noexcl"]["n_test"] == 0
    full = compare_orders(make_funcs(), WINDOW, k=99)
    assert full["block_noexcl"]["n_test"] > 0
    assert full["block_excl"]["n_test"] == 0


@pytest.mark.pure
def test_build_order_rejects_unknown():
    with pytest.raises(ValueError):
        build_order(make_funcs(), WINDOW, read_order="nonsense")


@pytest.mark.pure
def test_window_w2_takes_first_appearance():
    assert window_w2(make_funcs(), 2) == ["a.py", "b.py"]
    assert window_w2(make_funcs(), 3) == ["a.py", "b.py", "tests/test_b.py"]
    assert window_w2(make_funcs(), 99) == ["a.py", "b.py", "tests/test_b.py"]


@pytest.mark.pure
def test_window_w1_uses_file_ranking():
    class R:
        paths = ["b.py", "a.py", "tests/test_b.py"]
    assert window_w1(R, 2) == ["b.py", "a.py"]


@pytest.mark.pure
def test_candidates_check_plan_respects_read_budget():
    plan = build_candidates(make_funcs(), None, window_method="w2",
                            read_order="global", exclude_tests=True,
                            read_budget=2)
    assert len(plan.check_plan) == 2
    assert plan.stats["n_check_plan"] == 2
    assert plan.stats["read_budget"] == 2
    assert plan.stats["n_check_test"] == 0


@pytest.mark.pure
def test_candidates_floor_not_in_check_plan():
    """pool_floor 是候选宇宙的下限，不得进入检查计划。

    若它进入检查计划，就会绕开窗口与剔测试两个开关，2x2 消融会失效。
    """
    plan = build_candidates(make_funcs(), None, window_method="w2",
                            read_order="global", exclude_tests=True,
                            read_budget=3)
    check_keys = {f.key() for f in plan.check_plan}
    assert check_keys == {(f.path, f.qname) for f in plan.ordered[:3]}


@pytest.mark.pure
def test_candidates_reports_attribution():
    plan = build_candidates(make_funcs(), None, window_method="w2",
                            read_order="block", exclude_tests=False,
                            read_budget=4)
    st = plan.stats
    for key in ("n_window_files", "n_funcs_in_window_raw", "n_ordered",
                "n_floor", "n_floor_test", "n_check_plan", "n_candidates"):
        assert key in st, key
    assert st["first_window_file_is_test"] is False
    assert st["n_window_files"] == 3


@pytest.mark.pure
def test_candidates_floor_can_drop_tests():
    a = build_candidates(make_funcs(), None, read_budget=2)
    b = build_candidates(make_funcs(), None, read_budget=2, drop_test_in_floor=True)
    assert a.stats["n_floor_test"] >= b.stats["n_floor_test"]
