"""evident 定位器：Issue + 修复前快照 -> 文件 / 函数 / 跨度。

包名就叫 src，由 2026-11-13 架构基线裁定（不设 evident/ 层）。
在线流程与离线评价在同一包内，但 evaluation/ 只能被 cli/ 调用，
pipeline 及其在线依赖不得 import evaluation/ 下的任何模块。
"""

__version__ = "0.1.0"

LAYERS = (
    "config", "ir", "data", "index", "world", "selection",
    "evidence", "reasoning", "pipeline", "evaluation", "cli",
)
"""11 个功能层，自上而下单向依赖。cli 之外不得跨层反向依赖。"""
