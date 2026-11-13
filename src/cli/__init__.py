"""L10 命令行与验证。**唯一允许调用 evaluation 的层。**"""

from .run import main as run_main, run_batch
from .verify import (verify_bit_exact, verify_isolation,
                     verify_metrics, main as verify_main)

__all__ = ["run_main", "run_batch",
           "verify_bit_exact", "verify_isolation", "verify_metrics",
           "verify_main"]
