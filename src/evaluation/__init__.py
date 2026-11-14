"""L9 离线评价。**唯一允许读取 gold 的层。**

## 隔离的两条保证

1. **构造性**：本层的 gold.py 只能被 cli/ 调用。pipeline 及其在线依赖
   不得 import 本包，由 cli/verify.py 的 V-3 静态检查强制。
2. **时序性**：定位先产出并落盘 pred 与 trace，评测在之后独立进行。
   评测结果不能修改已保存的在线预测。

## 为什么要放在 src/ 内

评价口径（S1 主口径、五项指标、配对检验）是方法的一部分，不是外部工具。
放在 src 外会导致「哪份代码算官方口径」长期不清。放进来但隔离调用路径，
是同时满足两件事的做法。
"""

from .gold import load_gold, GoldTarget, GOLD_KEY, gold_files_of
from .metrics import (evaluate_one, recall_at_k, ndcg_at_k, file_mrr,
                      multi_full_at_k, EvalResult)
from .report import (mcnemar, exact_binom_two_sided, aggregate, format_table)

__all__ = [
    "load_gold", "GoldTarget", "GOLD_KEY", "gold_files_of",
    "evaluate_one", "recall_at_k", "ndcg_at_k", "file_mrr",
    "multi_full_at_k", "EvalResult",
    "mcnemar", "exact_binom_two_sided", "aggregate", "format_table",
]

# ---------------------------------------------------------------------------
# 2026-11-14 追加：新评价体系。
#
# **刻意不把 ranking.py 的函数摊到包顶层**：ranking.recall_at_k 与
# metrics.recall_at_k 同名但口径不同（m=0 时 None vs 0.0）。摊平会造成
# 静默覆盖，正是本项目反复出过事故的模式。调用方必须用模块限定名：
#
#     from src.evaluation import ranking, metrics
#     ranking.recall_at_k(...)   # 新协议，不可评价返回 None
#     metrics.recall_at_k(...)   # V-2 回归锚点，未命中记 0
# ---------------------------------------------------------------------------
from . import ranking, metrics, gold, report  # noqa: F401

__all__ += ["ranking", "metrics", "gold", "report"]
