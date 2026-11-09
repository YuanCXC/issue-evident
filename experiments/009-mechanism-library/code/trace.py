"""检查轨迹（trace）落盘：**纯观察者**，不参与任何决策。

设计约束（用户 2026-11-09 裁定，五条，逐条落到实现上）
=====================================================

1. **记录真实检查过程**
   每次源码读取落一条：任务编号、读取顺序（`seq`）、函数身份（path + qname +
   行区间）、实际读到的内容、本次读取成本、以及读后的累计成本（= 当时已消耗预算）。

2. **区分事实与判断**
   本模块只记录**事实**（读到了什么）。判断（支持 / 反证 / 未知）以字段形式预留，
   但 `p1_access` 的读接口**一律写 `undetermined`**，且**没有任何代码路径**
   能把事实读改写成判断。当前检查器确实不产生解释级判断，故落盘后全部是
   `undetermined` —— 这不是缺陷，是如实记录。要产出判断必须另建独立的判定过程。

3. **数据隔离**
   `Trace` 构造时只接受 `iid`，**不接收 gold**。`p1_runner` 在机制执行完毕、
   **评测之前**落盘，故轨迹在结构上不可能包含答案。`assert_no_gold()` 提供
   主动校验（扫描记录里是否出现 gold 的字符串形式）。

4. **不改变原有行为**
   本模块只做 append 与最后一次性写文件，不修改任何候选、不消费随机数、
   不改变调用顺序。`verify_trace.py` 用「开/关轨迹逐题比对定位输出」来证明。

5. **可重放**
   每条记录带 `content_sha256` 与实际内容。重放时重新读同一行区间，
   哈希必须一致；`seq` 与 `budget_after` 足以还原「第几步、依据什么、还剩多少预算」。

判断状态取值（本轮只可能出现第一种）
    undetermined   未判定 —— 读了源码但没有形成任何解释级判断
    support        支持某条错误假设
    counter        反证某条错误假设
    unknown        看过但仍无法判断
"""
from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

# 判断状态：本轮只有 undetermined 会被真实写入
JUDGMENTS = ("undetermined", "support", "counter", "unknown")

# 记录种类
KIND_READ = "read"        # 真正读到了源码内容
KIND_ACCESS = "access"    # 只拿到元数据/索引，未读内容


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


@dataclass
class Trace:
    """单题的检查轨迹。纯 append，不做任何决策。"""

    iid: str
    enabled: bool = True
    records: list = field(default_factory=list)
    # 隔离标记：构造后不允许被打开
    _gold_visible: bool = False

    # ---------- 记录（两个出口，对应 p1_access 的唯一内容出口） ----------
    def record_read(self, op: str, *, target: dict, lines, content: str,
                    budget_after: dict):
        """一次**真正读到源码内容**的读取。"""
        if not self.enabled:
            return
        self.records.append({
            "iid": self.iid,
            "seq": len(self.records) + 1,
            "kind": KIND_READ,
            "op": op,
            "target": target,
            "lines": [int(lines[0]), int(lines[1])],
            "content": content,
            "content_sha256": sha256_text(content),
            "chars": len(content),
            "lines_read": int(lines[1]) - int(lines[0]) + 1,
            "budget_after": budget_after,
            "judgment": "undetermined",
            "hypothesis_id": None,
            "support": None,
            "counter_evidence": None,
        })

    def record_access(self, op: str, *, target: dict, reason: str,
                      budget_after: dict, lines=None):
        """一次**没有拿到内容**的访问（无内容 / 空区间 / 无行号）。

        必须记：否则「机制尝试读过但失败」会被静默吞掉，
        使「读了多少」与「试过多少」混为一谈。
        """
        if not self.enabled:
            return
        self.records.append({
            "iid": self.iid,
            "seq": len(self.records) + 1,
            "kind": KIND_ACCESS,
            "op": op,
            "target": target,
            "lines": [int(lines[0]), int(lines[1])] if lines else None,
            "content": None,
            "content_sha256": None,
            "chars": 0,
            "lines_read": 0,
            "reason": reason,
            "budget_after": budget_after,
            "judgment": "undetermined",
            "hypothesis_id": None,
            "support": None,
            "counter_evidence": None,
        })

    # ---------- 判断接口（本轮无调用者，为下一步预留） ----------
    def record_judgment(self, seq: int, judgment: str, *,
                        hypothesis_id: str | None = None,
                        support: str | None = None,
                        counter_evidence: str | None = None):
        """给某一步补一条判断。**本轮没有任何代码调用它。**

        为什么不预先调用：用户裁定「当前没有产生判断就标记未判定，不能事后补造」。
        本方法存在只为说明槽位的形状，并让下一步的判定过程有落点。
        一旦被调用，`verify_trace.py` 的「全部 undetermined」校验会失败——
        这是有意的，避免偷偷把事实记录改写成判断记录。
        """
        if judgment not in JUDGMENTS:
            raise ValueError(f"非法判断状态 {judgment}")
        if judgment == "undetermined":
            raise ValueError("回填 undetermined 等于伪造，拒绝")
        for r in self.records:
            if r["seq"] == seq:
                r["judgment"] = judgment
                r["hypothesis_id"] = hypothesis_id
                r["support"] = support
                r["counter_evidence"] = counter_evidence
                return
        raise KeyError(f"无 seq={seq} 的记录")

    # ---------- 隔离校验 ----------
    def assert_no_gold(self, gold_texts):
        """主动校验：轨迹里不得出现 gold 的字符串形式。"""
        if self._gold_visible:
            raise RuntimeError("trace 被标记为可见 gold，违反隔离约束")
        blob = json.dumps(self.records, ensure_ascii=False)
        for g in gold_texts:
            if g and g in blob:
                raise AssertionError(f"轨迹中出现疑似 gold 内容: {g!r}")

    def stats(self) -> dict:
        reads = [r for r in self.records if r["kind"] == KIND_READ]
        acc = [r for r in self.records if r["kind"] == KIND_ACCESS]
        return {
            "iid": self.iid,
            "n_records": len(self.records),
            "n_reads": len(reads),
            "n_access": len(acc),
            "chars": sum(r["chars"] for r in reads),
            "lines": sum(r["lines_read"] for r in reads),
            "ops": sorted({r["op"] for r in self.records}),
            "judgments": {j: sum(1 for r in self.records if r["judgment"] == j)
                          for j in JUDGMENTS},
        }


class TraceSink:
    """一批题的轨迹落盘器。写入 `trace.jsonl.gz`，一行一题。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, traces):
        with gzip.open(self.path, "wb") as raw:
            for t in traces:
                d = {"iid": t.iid, "stats": t.stats(), "records": t.records}
                raw.write((json.dumps(d, ensure_ascii=False) + "\n").encode("utf-8"))
        return self.path
