"""L3 命令行入口。唯一允许调用 evaluation 的层。

子模块按需导入，避免 `python -m src.cli.faithful` 的 sys.modules 预载告警。
"""
__all__: list = []
