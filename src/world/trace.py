"""执行轨迹：纯观察者。

## 三条不可破的约束

1. **不改变任何行为。** 轨迹开着与关着，预测结果必须逐位相同。
2. **不接受 gold。** 构造函数里没有 gold 参数，这是构造性隔离。
3. **在评测之前定型。** 轨迹记录完才调评测，评测在时间上不可能回写轨迹。

第 2 条最重要：早期实现把 gold 传进轨迹用于「标注哪些读命中」,
那就使得轨迹文件本身成了答案泄漏渠道。现在改为：轨迹只记读到了什么，
命中与否由评测阶段事后计算。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class Trace:
    """单题的轨迹。事件按发生顺序追加，不重排、不删除。"""

    iid: str
    events: List[Dict] = field(default_factory=list)
    _seq: int = 0

    def record(self, kind: str, **payload) -> Dict:
        """追加一条事件。返回该事件，便于调用方立即引用。"""
        self._seq += 1
        ev = {"seq": self._seq, "kind": kind}
        ev.update(payload)
        self.events.append(ev)
        return ev

    def record_read(self, path: str, qname: str, lines: tuple,
                    chars: int, op: str = "read") -> Dict:
        return self.record("read", path=path, qname=qname,
                           lines=list(lines), chars=chars, op=op)

    def record_step(self, stage: str, action: str, **payload) -> Dict:
        return self.record("step", stage=stage, action=action, **payload)

    def record_call(self, tag: str, prompt_chars: int, usage: Dict) -> Dict:
        return self.record("call", tag=tag, prompt_chars=prompt_chars,
                           usage=usage or {})

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for ev in self.events:
            out[ev["kind"]] = out.get(ev["kind"], 0) + 1
        return out

    def summary(self) -> Dict:
        return {"iid": self.iid, "n_events": len(self.events),
                "counts": self.counts()}

    def __len__(self):
        return len(self.events)
