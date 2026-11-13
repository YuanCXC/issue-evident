"""L5 候选构造：窗口、读序、检查名额分配。**核心创新层**。

本层的三个文件各自只做一件事，且必须能独立消融：

  window.py      哪些文件有资格进入候选（W1 / W2 可切换）
  read_order.py  窗口内函数谁先被读（block / global x 剔测试 与否）
  candidates.py  把上述两者 + 预算合成为实际检查计划

## 为什么这一层必须独立

它是本项目唯一被验证有强效应的机制所在：
  K=10  26.08% -> 38.71%（+12.63pp，p<0.0001）
  K=6   23.12% -> 32.80%（+9.68pp）

若把读序埋进检索器或候选构造函数内部，就无法：
  · 做 2x2 因子消融（排序 x 剔测试）；
  · 在换读序时不碰检索器与模型推理；
  · 说清增益到底来自「窗口变了」还是「名额分配变了」。

## 本层不做什么

不重算 BM25、不读源码、不调模型、不读 gold。
"""

from .window import window_w1, window_w2, build_window, window_coverage
from .read_order import (build_order, order_block, order_global,
                         order_stats, compare_orders,
                         READ_ORDER_BLOCK, READ_ORDER_GLOBAL)
from .candidates import CandidatePlan, build_candidates

__all__ = [
    "window_w1", "window_w2", "build_window", "window_coverage",
    "build_order", "order_block", "order_global", "order_stats", "compare_orders",
    "READ_ORDER_BLOCK", "READ_ORDER_GLOBAL",
    "CandidatePlan", "build_candidates",
]
