"""文件窗口策略（S2.5 的前半）。

## 两个窗口，来源完全不同

  W2  全仓**函数序**里首次出现的前 N 个不同文件。
      这是生产实际使用的口径：候选由函数排名驱动，文件只是被函数带出来的。
      function_index 决定函数序 -> W2 就跟着变。
      这就是为什么多查询（改函数序）能改变窗口，而重排文件层不能。

  W1  文件层四路 RRF 的前 N 个文件（file_index.s0_paths）。
      独立于函数序，覆盖更高（241/300 vs 221/300）。

## 为什么默认 W2

P2（W1）对 P1（W2）：K=10 为 40.59% vs 38.71%，差 +1.88pp，
但配对 McNemar p=0.1185，K=6 p=0.0654，K=20 p=0.6636 —— **三个 K 全部不显著**。

按预注册裁定「在相同实际预算下，P2 能不能稳定优于 P1？如果不能，直接采用 P1」，
故默认 W2。W1 保留为可切换方法，因为它的文件覆盖确实更高，
在别的组合下可能有用（如 W1 + 多查询 = 43.28%，但那与 W2 + 多查询未做过配对检验）。

## 一处必须记住的耦合

W2 的定义绑定在函数序上。所以：
  · 改 function_index 的排序 -> W2 内容变 -> 读序与窗口同时变，两个效应混在一起；
  · 改读序 -> W2 内容不变（窗口只看文件是否出现，不看顺序）。
做消融时必须分清是在动哪一个。
"""

from __future__ import annotations

from typing import List, Sequence

from ..config.registry import WINDOW_W1, WINDOW_W2


def window_w2(function_order: Sequence, n_files: int = 15) -> List[str]:
    """W2：全仓函数序里首次出现的前 n_files 个不同文件。

    注意取的是**函数序**（BM25 排名），不是文件层排名。
    一个文件只要有任意一个函数排得靠前，它就会进窗口。
    """
    files: List[str] = []
    seen = set()
    for f in function_order:
        p = f.path
        if p in seen:
            continue
        seen.add(p)
        files.append(p)
        if len(files) >= n_files:
            break
    return files


def window_w1(file_ranking, n_files: int = 15) -> List[str]:
    """W1：文件层四路 RRF 的前 n_files 个文件。"""
    return list(file_ranking.paths[:n_files])


def build_window(method: str, function_order: Sequence, file_ranking,
                 n_files: int = 15) -> List[str]:
    """统一入口：返回窗口文件列表（有序）。"""
    if method == WINDOW_W2:
        return window_w2(function_order, n_files)
    if method == WINDOW_W1:
        return window_w1(file_ranking, n_files)
    raise ValueError("未知窗口方法 %r，可选 %s" % (method, (WINDOW_W1, WINDOW_W2)))


def window_coverage(window_files: Sequence[str], gold_files: Sequence[str]) -> bool:
    """该窗口是否覆盖任一 gold 文件。**只在评测层调用**。

    放在这里是因为它是窗口的定义性指标，但它需要 gold —— 故本函数
    绝不能被在线流程调用。见 evaluation/gold.py 的隔离声明。
    """
    return bool(set(window_files) & set(gold_files))
