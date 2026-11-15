"""冻结的忠实复现配置。运行期不得改写。

逐项对齐 baselines/agentless/config/reproduction.json 与 README_swebench.md 三段命令。
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from .paths import PATHS

UPSTREAM_COMMIT = "5ce5888b9f149beaace393957a55ea8ee46c9f71"

@dataclass(frozen=True)
class FaithfulSettings:
    upstream_commit: str = UPSTREAM_COMMIT
    @property
    def upstream(self) -> Path:
        return (PATHS.root / "baselines" / "agentless" / "upstream" / self.upstream_commit)
    @property
    def vendored_deps(self) -> Path:
        return Path(r"E:\Code_Personal\Subject\evident-beta\data\外部资源\baselines\pythondeps")
    # 三段命令参数（两个独立的 top_n，不可混用）
    combine_top_n: int = 5   # 1c 文件票投票融合，beta native.py:174
    related_top_n: int = 3   # 2 相关元素窗口，localize.py:176 / native.py:178
    chunk_size: int = 512
    chunk_overlap: int = 0
    compress_assign_total_lines: int = 30
    compress_assign_prefix_lines: int = 10
    compress_assign_suffix_lines: int = 10
    max_retries: int = 5
    max_context: int = 128000
    temperature_related: float = 0.0
    retry_temperature_related: float = 1.0
    num_samples_edit: int = 4
    temperature_edit: float = 0.8
    # 口径
    gold_key: str = "S1"
    micro_denominator: int = 372
    macro_denominator: int = 294
    file_denominator: int = 300
    ks: tuple = (1, 3, 5, 6, 8, 10, 20)
    historical_ks: tuple = (6, 8, 10, 20)
    output_top_k: int = 10
    # 模型角色（凭据一律读 .env，不落盘）
    llm_model: str = "Qwen/Qwen3-8B"
    embedding_model: str = "BAAI/bge-m3"
    enable_thinking: bool = False
    seed: int = 0
    workers: int = 1

FAITHFUL = FaithfulSettings()
