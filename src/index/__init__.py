"""L3 文件与函数检索：两套排名的产生地。

本层只产出**排名**，不产出候选集、不做预算分配。
候选构造在 L5 selection/，两者分开是为了让「检索准不准」与
「名额怎么分配」能各自归因——这正是核心创新所处的位置。

两个索引：
  FileIndex      四路 RRF  -> s0_paths（W1 的来源）
  FunctionIndex  BM25 排序  -> functions（全仓函数序，W2 与读序的来源）

本层不读 Gold、不读 patch。输入的查询词来自 data/issues.issue_terms，
即只有 issue 正文。
"""

from .file_index import (FileIndex, FileRanking, is_test_path,
                         ROUTE_CONTENT, ROUTE_PATH, ROUTE_SYMBOL, ROUTE_PRF)
from .function_index import FunctionIndex, FunctionRecord
from .multiquery import split_queries, fuse, LEVEL_SECTION, LEVEL_FULL

__all__ = [
    "FileIndex", "FileRanking", "is_test_path",
    "ROUTE_CONTENT", "ROUTE_PATH", "ROUTE_SYMBOL", "ROUTE_PRF",
    "FunctionIndex", "FunctionRecord",
    "split_queries", "fuse", "LEVEL_SECTION", "LEVEL_FULL",
]
