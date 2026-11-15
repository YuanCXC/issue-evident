"""evident：以有源码忠实底座为核心的仓库级问题定位研究包。

2026-11-15 用户裁定「src 可以清理」：清除旧 P1/F2 机制适配层，
围绕冻结作者源码重建。旧实现的 11 层结构已删除，git 历史可恢复。

保留逐字不动：
- src/evaluation/ —— 用户拍板的 S1 评价协议（唯一允许读 gold 的层）。
- src/config/paths.py —— 只读数据边界与路径解析。

新增：
- src/config/faithful.py —— 冻结复现配置。
- src/faithful/ —— 适配、复现、闸门、评测的编排层。
- src/cli/faithful.py —— S0–S5 命令行入口。
"""
__version__ = "0.2.0"
LAYERS = ("config", "faithful", "evaluation", "cli")
