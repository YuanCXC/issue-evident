"""L0 路径解析：全系统**唯一**计算仓库根的地方。

## 为什么必须集中

重写前的 38 个模块里有 20 多处各自写 Path(__file__).resolve().parents[3]。
包结构一变（例如从 experiments/009/code/ 迁到 src/config/），层数就变，
每一处都要改，漏一处就是运行期静默读到空目录。

本模块把「层数」这件事收敛成一个常量，其它模块一律只用 PATHS 的属性。

## 数据来源分三类（必须区分，不得混为一谈）

1. data/ 只读原料 —— 任务定义与仓库快照 SQLite。任何运行不得回写。
2. runs/early-probes/002 派生资产 —— 快照映射、Gold 标签。**由历史实验产出，不是原始数据**，
   但当前无法从 data/ 独立重建，故必须显式声明为外部依赖并在 README 标注。
3. 运行产物 —— 由本系统写出，位置由调用方指定，不在本模块写死。

第 2 类是重写后最容易出问题的地方：它看着像数据，实际是实验产物。
本模块用 DERIVED 前缀把它与 DATA 分开命名，避免有人以为可以随意重算。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
"""仓库根目录。当前文件在 <root>/src/config/paths.py，故上溯 2 层。

这一行是全系统唯一计算层数的位置。改包结构只改这里。
"""


@dataclass(frozen=True)
class Paths:
    """冻结的路径集合。构造后不可变，避免运行中被改写。"""

    root: Path = ROOT

    # ---- 只读原料（data/）----
    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def db(self) -> str:
        """仓库快照 SQLite。只读 URI + immutable，物理上禁止回写。"""
        p = self.data / "原始数据" / "repository_runtime_benchmark.sqlite3"
        return f"file:{p}?mode=ro&immutable=1"

    @property
    def db_file(self) -> Path:
        return self.data / "原始数据" / "repository_runtime_benchmark.sqlite3"

    @property
    def issues_jsonl(self) -> Path:
        return self.data / "原始数据" / "SWE-bench" / "jsonl" / "test.jsonl"

    @property
    def lite_ids_json(self) -> Path:
        return self.data / "处理数据" / "公开基准" / "swebenchlitevalidated.json"

    @property
    def verified_json(self) -> Path:
        return self.data / "处理数据" / "公开基准" / "swebenchverified.json"

    # ---- 派生资产（runs/early-probes/002，实验产物，不可由 data/ 独立重建）----
    @property
    def derived_snapshot_map(self) -> Path:
        """iid -> snapshot_id / repo 的映射。**不含 Gold**，Online 可用。"""
        return (self.root / "runs" / "002" / "20261108T0117-mtcensus" /
                "features_source.jsonl")

    @property
    def derived_gold(self) -> Path:
        """Gold 标签（S1 主口径）。**只允许 evaluation 层读取**。"""
        return (self.root / "runs" / "002" / "20261108T0117-mtcensus" /
                "labels_full2294.jsonl")

    # ---- 运行产物 ----
    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def scratch(self) -> Path:
        return self.root / "scratch"

    # ---- 凭据 ----
    @property
    def env_file(self) -> Path:
        return self.root / ".env"

    # ---- 自检 ----
    def missing(self) -> list:
        """返回缺失的必需路径清单，供 cli 启动时一次性报错。"""
        required = {
            "db": self.db_file,
            "issues": self.issues_jsonl,
            "lite_ids": self.lite_ids_json,
            "derived_snapshot_map": self.derived_snapshot_map,
            "derived_gold": self.derived_gold,
        }
        return [name for name, p in required.items() if not Path(p).exists()]


PATHS = Paths()
"""全局默认路径实例。允许调用方显式传入自定义 Paths 以支持测试与迁移。"""


def get_paths() -> Paths:
    """取当前生效的路径。保留为函数，便于日后接入环境变量覆盖。"""
    override = os.environ.get("EVIDENT_ROOT")
    if override:
        return Paths(root=Path(override).resolve())
    return PATHS
