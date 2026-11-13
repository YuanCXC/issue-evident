"""候选检查顺序（S2.5 核心创新）。

## 这个模块解决什么问题

分层定位系统（Agentless / CuraLoc F=10,T=3 / BugCerberus / CoSIL）的共同结构是：
**先选文件，再在文件内分配读名额**。文件边界同时是名额边界。

于是出现一个在它们架构里不可见的问题：当一个文件里有很多函数时，
全部读名额会被这一个文件吃掉，即使窗口里还有别的文件更可能有目标。

## 实测的代价（267 题）

  前 20 个读落在 1 个文件的题          167/267 = 62.5%
  前 20 个读的中位文件数               1.0
  第 1 个文件就是测试文件的题          96/267 = 36.0%
  测试实体占读名额                     2275/5340 = 42.6%

  前 10 次检查覆盖文件数  块序 1.18  ->  全局序 5.68

## 解耦做法

把「文件窗口」（哪些文件有资格）与「读名额」（先读谁）分开：

  window.py   决定哪些文件进入窗口         -> 输入给本模块
  read_order  决定窗口内函数谁先读          -> 本模块
  candidates  把顺序变成实际检查计划        -> 下一层

## 两个独立开关（必须分离）

  order         block | global
  exclude_tests False | True

这两个因素**必须能独立切换**，因为它们的效应分解在 K=6 与 K=10 上不同：

  K=10   剔测试 +7.53pp   排序 +5.11pp   合计 +12.63pp
  K=6    剔测试 +7.53pp   排序 +2.15pp   合计 +9.68pp

剔测试的贡献在两个 K 上完全相同（+28 gold），排序的贡献减半。
若把两者合成一个开关，就无法发现这一点，也无法复现 2x2 因子表。
"""

from __future__ import annotations

from typing import Dict, List, Sequence

from ..config.registry import READ_ORDER_BLOCK, READ_ORDER_GLOBAL, READ_ORDER_METHODS
from ..index.file_index import is_test_path

SORT_KEY_BLOCK = "block"
SORT_KEY_GLOBAL = "global"


def _key_block(f) -> tuple:
    """块序内的文件内排序键。与旧实现一致：先 s0_rank 再 qname。"""
    return (f.s0_rank, f.qname)


def _key_global(f) -> tuple:
    """全局排序键。**(s0_rank, path, qname) 三级全部必须**，
    只用 s0_rank 时同分函数的相对次序不确定，无法逐位复现。"""
    return (f.s0_rank, f.path, f.qname)


def order_block(records: Sequence, window_files: Sequence[str],
                exclude_tests: bool = False) -> List:
    """文件块拼接序：一个文件的全部函数读完，再读下一个文件。

    这是**生产历史读序**，也是本模块要修复的缺陷本身。
    保留它是因为 2x2 消融需要它作为对照臂（P0）。
    """
    by_path: Dict[str, List] = {}
    for f in records:
        if exclude_tests and is_test_path(f.path):
            continue
        by_path.setdefault(f.path, []).append(f)
    out: List = []
    for p in window_files:
        fs = by_path.get(p) or []
        fs.sort(key=_key_block)
        out.extend(fs)
    return out


def order_global(records: Sequence, window_files: Sequence[str],
                 exclude_tests: bool = False) -> List:
    """全局函数序：窗口内全部函数按 s0_rank 统一排序。

    **这是修复方案。** 与块序的唯一差别是不再被文件边界切断：
    一个文件里排第 500 的函数，会排在另一个文件里排第 3 的函数之后，
    不管它们属不属于同一个文件。
    """
    window = set(window_files)
    out = [f for f in records
           if f.path in window and not (exclude_tests and is_test_path(f.path))]
    out.sort(key=_key_global)
    return out


ORDER_FUNCS = {
    READ_ORDER_BLOCK: order_block,
    READ_ORDER_GLOBAL: order_global,
}


def build_order(records: Sequence, window_files: Sequence[str],
                read_order: str = READ_ORDER_BLOCK,
                exclude_tests: bool = False) -> List:
    """统一入口。返回按检查顺序排列的函数记录列表。"""
    fn = ORDER_FUNCS.get(read_order)
    if fn is None:
        raise ValueError("未知读序 %r，可选 %s" % (read_order, ORDER_METHODS_HINT))
    return fn(records, window_files, exclude_tests=exclude_tests)


ORDER_METHODS_HINT = ", ".join(READ_ORDER_METHODS)


def order_stats(ordered: Sequence, k: int = 10) -> dict:
    """读序的质量画像。用于报告，不参与决策。

    返回前 k 个读覆盖的文件数、其中测试函数个数、首个文件是否为测试文件。
    这几个量是「读序是否被单文件锁死」的直接可观测证据。
    """
    head = list(ordered[:k])
    files = []
    seen = set()
    for f in head:
        if f.path not in seen:
            seen.add(f.path)
            files.append(f.path)
    return {
        "k": k,
        "n_files": len(files),
        "n_test": sum(1 for f in head if is_test_path(f.path)),
        "first_is_test": bool(head) and is_test_path(head[0].path),
        "first_path": head[0].path if head else None,
    }


def compare_orders(records: Sequence, window_files: Sequence[str],
                   k: int = 10) -> dict:
    """2x2 四格的读序画像，用于快速检查两条链路是否真的不同。"""
    out = {}
    for ro in (READ_ORDER_BLOCK, READ_ORDER_GLOBAL):
        for ex in (False, True):
            name = "%s_%s" % (ro, "excl" if ex else "noexcl")
            ordered = build_order(records, window_files, ro, ex)
            st = order_stats(ordered, k=k)
            st["n_total"] = len(ordered)
            out[name] = st
    return out
