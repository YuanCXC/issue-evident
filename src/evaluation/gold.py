"""Gold 标签读取。**全系统唯一读答案的地方。**

## 口径：S1

S1 = 每个 hunk 取最小命中符号，并列全收。这是 002《多目标定位普查报告》
预注册冻结的主口径，001/004/005/007 全部一致。

S2 全收是上界、S4 顶层是下界，二者**仅作敏感性分析**，不进主分母。
切换口径必须改 GOLD_KEY 常量并在报告里显式标注——不允许静默换口径。

## 历史事故

本模块曾在 2026-11-09 之前误按 S4 优先取目标集，导致 74/294 题的目标集
与主口径不一致（多收 84 个、漏 17 个），指标与既有实验全部不可比。
这就是为什么口径写成一个常量而不是参数。

## 六道题没有函数级目标

Lite 300 里有 6 题的改动不落在任何函数上（只改配置/类定义），
它们 targets 为空但 gold_files 有 1 个。这 6 题只参与文件级指标，
不参与函数级指标——分母必须在报告里写明，否则会被当成漏算。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..config.paths import PATHS

GOLD_KEY = "S1"
"""真值口径。**必须**与 001/004/005/007 一致。"""


@dataclass
class GoldTarget:
    """一题的 gold。"""

    iid: str
    targets: List[Tuple[str, str]] = field(default_factory=list)
    gold_files: List[str] = field(default_factory=list)
    gold_key: str = GOLD_KEY

    @property
    def m(self) -> int:
        return len(self.targets)

    @property
    def function_level(self) -> bool:
        return bool(self.targets)

    def key_set(self) -> set:
        return set(self.targets)


def load_gold(iids: Iterable[str] = None, gold_key: str = GOLD_KEY,
              path: Path = None) -> Dict[str, GoldTarget]:
    """读 gold。返回 {iid: GoldTarget}。

    只保留至少有一个函数级或文件级目标的题。
    """
    want = set(iids) if iids is not None else None
    p = Path(path or PATHS.derived_gold)
    out: Dict[str, GoldTarget] = {}
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            iid = d.get("iid")
            if want is not None and iid not in want:
                continue
            raw = (d.get("targets") or {}).get(gold_key) or []
            tset = [(t[0], t[1]) for t in raw]
            gfiles = [g["path"] for g in (d.get("gold_files") or [])
                      if isinstance(g, dict) and g.get("path")]
            if tset or gfiles:
                out[iid] = GoldTarget(iid=iid, targets=tset,
                                      gold_files=gfiles, gold_key=gold_key)
    return out


def gold_files_of(gt: GoldTarget) -> List[str]:
    """该题的真实文件清单。**用于文件级指标，不参与候选生成。**"""
    return list(gt.gold_files)
