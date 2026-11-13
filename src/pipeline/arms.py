"""冻结的实验组：每个臂是一份完整、不可变的策略配置。

## registry 与 arms 的分工

  registry.py  登记「有哪些方法可用」（能力全集）
  arms.py      登记「某个实验组用了哪一组方法」（全集里的具体点）

两者不能混：registry 是全集，arms 是全集里的具体组合。

## 为什么臂必须不可变

臂是预注册的。运行期改臂等于事后调参，全部读数都要重算。
故 ArmSpec 是 frozen dataclass，apply_arm 返回新 Settings 而不改原对象。

## 已冻结的四个臂（候选构造 2x2）

  P0   W2 + block  + 不剔测试    生产历史读序
  P1n  W2 + global + 不剔测试    只改排序（归因用隔离臂）
  P1   W2 + global + 剔测试      **读序修复**
  P2   W1 + global + 剔测试      换窗口

P1n 存在的理由：P1 相对 P0 同时动了两个变量（排序 + 剔测试），
不隔离就无法说清 p 值来自哪一项。P1n 与 P1 只差剔不剔，
与 P0 只差排序，两两相减各自归因。P1n 不进主表。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, Tuple

from ..config.settings import Settings, SETTINGS


@dataclass(frozen=True)
class ArmSpec:
    """一个实验臂。所有臂共用同一份代码，只有这里不同。"""

    name: str
    window_method: str
    read_order: str
    exclude_tests: bool
    notes: str = ""
    evidence: str = ""

    def apply(self, base: Settings = None) -> Settings:
        """产出该臂对应的完整配置。**返回新对象，不改 base。**"""
        b = base or SETTINGS
        return b.replace(window_method=self.window_method,
                         read_order=self.read_order,
                         exclude_tests=self.exclude_tests)


ARMS: Dict[str, ArmSpec] = {
    "P0": ArmSpec(
        "P0", "w2", "block", False,
        "W2 窗口 + 文件块拼接序 + 不剔测试（生产历史读序）",
        "K=6 86/372 = 23.12%；K=10 97/372 = 26.08%"),
    "P1n": ArmSpec(
        "P1n", "w2", "global", False,
        "W2 窗口 + 全局序 + 不剔测试（只改排序，归因用隔离臂）",
        "K=6 101/372 = 27.15%；K=10 114/372 = 30.65%"),
    "P1": ArmSpec(
        "P1", "w2", "global", True,
        "W2 窗口 + 全局序 + 剔测试（读序修复，本项目采用）",
        "K=6 122/372 = 32.80%；K=10 144/372 = 38.71%；vs P0 p<0.0001"),
    "P2": ArmSpec(
        "P2", "w1", "global", True,
        "W1 窗口 + 全局序 + 剔测试（换窗口）",
        "K=6 130/372 = 34.95%；K=10 151/372 = 40.59%；vs P1 p=0.1185 不显著"),
}

ARM_NAMES: Tuple[str, ...] = tuple(ARMS)


def get_arm(name: str) -> ArmSpec:
    if name not in ARMS:
        raise KeyError("未知臂 %r，可选 %s" % (name, ARM_NAMES))
    return ARMS[name]


def apply_arm(name: str, base: Settings = None) -> Settings:
    return get_arm(name).apply(base)


def factor_table() -> Dict[str, Dict[Tuple[str, bool], str]]:
    """2x2 因子表：排序 x 剔测试 -> 臂名。

    这张表是「两个开关正交」的形式化表达，也是消融的枚举依据。
    """
    return {
        "block": {(False,): "P0", (True,): "B_block_excl"},
        "global": {(False,): "P1n", (True,): "P1"},
    }
