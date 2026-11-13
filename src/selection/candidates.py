"""候选集构造与检查名额分配（S2.5 的后半）。

## 职责边界（严格）

  做：把 窗口 x 读序 x 预算 合成为一份「有序候选 + 实际检查计划」
  不做：重算 BM25（那是 index 层）
  不做：读源码（那是 world 层）
  不做：调模型（那是 reasoning 层）
  不做：读 gold（那是 evaluation 层）

## 两个预算必须分开

  read_budget    实际允许检查多少个函数体（进模型上下文的量）
  output_budget  最终允许返回多少个候选（评测分母上的 K）

重写前这两个量共用 budget 参数，导致「K=6 的生产读数」与「K=10 的离线召回」
被反复混用。这里用两个独立字段，且检查计划里**同时记录**两者，
使报告无法再把它们混为一谈。

## pool_floor 的作用与代价

全仓函数序前 N 名无条件并入候选。存在的理由：保证候选宇宙不小于
零调用基线（P0）的 top-10 所能触及的范围，否则「加了机制反而更差」里
会混进「候选宇宙被自己的策略缩小了」这个无关因素。

代价：这 N 个函数**不经过窗口过滤**，也不经过剔除测试。
实测 20 题：pool_floor 的 20 个里平均 9.8 个（48.8%）是测试函数。
故本模块提供 drop_test_in_floor 开关，让这条路径也能被消融。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from ..config.settings import CandidateSettings
from ..index.file_index import is_test_path
from .read_order import build_order
from .window import build_window


@dataclass
class CandidatePlan:
    """一次候选构造的完整结果与归因记录。"""

    window_files: List[str] = field(default_factory=list)
    """窗口文件（有序）。"""

    ordered: List = field(default_factory=list)
    """窗口内函数按读序排列（已按 exclude_tests 过滤）。"""

    pool_floor: List = field(default_factory=list)
    """全仓序前 N 名（可能含窗口外、含测试）。"""

    check_plan: List = field(default_factory=list)
    """实际检查计划 = ordered 的前 read_budget 个。**这是真正会读的**。"""

    stats: Dict = field(default_factory=dict)
    """归因统计：各环节剔除了多少、剩多少。"""

    def candidates(self) -> List:
        """候选宇宙 = 窗口内有序 + pool_floor 补充（保序去重）。"""
        seen = set()
        out = []
        for f in list(self.ordered) + list(self.pool_floor):
            k = f.key()
            if k in seen:
                continue
            seen.add(k)
            out.append(f)
        return out

    def check_keys(self) -> List[tuple]:
        return [f.key() for f in self.check_plan]


def build_candidates(function_order: Sequence, file_ranking,
                     settings: CandidateSettings = None,
                     window_method: str = "w2",
                     read_order: str = "block",
                     exclude_tests: bool = False,
                     read_budget: int = 6,
                     drop_test_in_floor: bool = False) -> CandidatePlan:
    """构造候选与检查计划。

    步骤（逐条可复核）：
      1. 取窗口文件（W1 或 W2）
      2. 窗口内函数按读序排序，按 exclude_tests 过滤
      3. 并入 pool_floor（全仓序前 N）
      4. 检查计划 = 第 2 步的前 read_budget 个
         **注意：pool_floor 不进检查计划**，它是候选宇宙的下限保证，
         不是读序的一部分。若让它参与读序，就会绕开窗口与剔测试这两个开关，
         消融会失效。
    """
    cs = settings or CandidateSettings()
    window_files = build_window(window_method, function_order, file_ranking,
                                n_files=cs.file_window)

    ordered = build_order(function_order, window_files,
                          read_order=read_order, exclude_tests=exclude_tests)
    if cs.per_file > 0:
        # 每文件截断（旧配置的塌陷主因，默认 0 = 不截断）
        kept, seen = [], {}
        for f in ordered:
            seen[f.path] = seen.get(f.path, 0) + 1
            if seen[f.path] <= cs.per_file:
                kept.append(f)
        ordered = kept

    floor = list(function_order[:cs.pool_floor])
    if drop_test_in_floor:
        floor = [f for f in floor if not is_test_path(f.path)]

    plan = CandidatePlan(
        window_files=window_files,
        ordered=ordered,
        pool_floor=floor,
        check_plan=ordered[:max(0, int(read_budget))],
    )

    # ---- 归因统计 ----
    floor_set = {f.key() for f in floor}
    in_window = [f for f in function_order if f.path in set(window_files)]
    plan.stats = {
        "window_method": window_method,
        "read_order": read_order,
        "exclude_tests": bool(exclude_tests),
        "n_window_files": len(window_files),
        "n_window_files_test": sum(1 for p in window_files if is_test_path(p)),
        "first_window_file_is_test": bool(window_files)
        and is_test_path(window_files[0]),
        "n_funcs_in_window_raw": len(in_window),
        "n_funcs_in_window_test": sum(1 for f in in_window if is_test_path(f.path)),
        "n_ordered": len(ordered),
        "n_floor": len(floor),
        "n_floor_test": sum(1 for f in floor if is_test_path(f.path)),
        "n_floor_outside_window": sum(
            1 for f in floor if f.path not in set(window_files)),
        "n_floor_not_in_ordered": sum(1 for f in floor if f.key() not in {g.key() for g in ordered}),
        "read_budget": int(read_budget),
        "n_check_plan": len(plan.check_plan),
        "n_candidates": len(plan.candidates()),
        "n_check_test": sum(1 for f in plan.check_plan if is_test_path(f.path)),
        "n_check_files": len({f.path for f in plan.check_plan}),
    }
    return plan
