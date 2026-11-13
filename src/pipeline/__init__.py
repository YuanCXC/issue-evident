"""L8 流程编排。**唯一对外入口是 locator.py。**

## 三个文件的分工

  arms.py         冻结的实验组（P0 / P1n / P1 / P2 及后续）
  single_round.py 单轮流程：1 次拆分 + 1 次判断
  multi_round.py  多轮流程：1 次拆分 + N 轮判断（实验性）
  locator.py      对外 API：定位一条 issue，返回预测 + 轨迹 + 账本

## 边界

本层是唯一允许**横向**调用其它在线层的层（config / data / index /
world / selection / evidence / reasoning）。

**不得 import evaluation。** 这不是约定，是构造性要求：
pipeline 先产出并定型预测与轨迹，评测在 cli 层事后进行。
若 pipeline 能拿到 gold，隔离就靠自觉了。
"""

from .arms import ArmSpec, ARMS, ARM_NAMES, get_arm, apply_arm
from .locator import Locator, LocateResult
from .single_round import run_single_round
from .multi_round import run_multi_round

__all__ = [
    "ArmSpec", "ARMS", "ARM_NAMES", "get_arm", "apply_arm",
    "Locator", "LocateResult",
    "run_single_round", "run_multi_round",
]
