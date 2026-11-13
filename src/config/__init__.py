"""L0 配置层：路径解析、参数、方法注册。

只依赖标准库，不得 import 任何其它层。
"""

from .paths import Paths, PATHS, ROOT, get_paths
from .settings import (Settings, SETTINGS, ReadBudget, OutputBudget,
                       CandidateSettings, RetrievalSettings, ModelSettings,
                       EvidenceSettings)
from .registry import (Registry, MethodSpec, REGISTRY, REGISTRY_OBJ,
                       WINDOW_METHODS, READ_ORDER_METHODS, FILE_METHODS,
                       QUERY_METHODS, REPRESENTATION_METHODS,
                       FEEDBACK_METHODS, RANKING_METHODS,
                       MATURITY_VERIFIED, MATURITY_EXPERIMENTAL,
                       MATURITY_UNVERIFIED, stage_table)

__all__ = [
    "Paths", "PATHS", "ROOT", "get_paths",
    "Settings", "SETTINGS", "ReadBudget", "OutputBudget",
    "CandidateSettings", "RetrievalSettings", "ModelSettings", "EvidenceSettings",
    "Registry", "MethodSpec", "REGISTRY", "REGISTRY_OBJ",
    "WINDOW_METHODS", "READ_ORDER_METHODS", "FILE_METHODS", "QUERY_METHODS",
    "REPRESENTATION_METHODS", "FEEDBACK_METHODS", "RANKING_METHODS",
    "MATURITY_VERIFIED", "MATURITY_EXPERIMENTAL", "MATURITY_UNVERIFIED",
    "stage_table",
]
