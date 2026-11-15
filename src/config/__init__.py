"""L0 配置层：只依赖标准库。"""
from .paths import Paths, PATHS, ROOT, get_paths
from .faithful import FaithfulSettings, FAITHFUL
__all__ = ["Paths", "PATHS", "ROOT", "get_paths",
           "FaithfulSettings", "FAITHFUL"]
