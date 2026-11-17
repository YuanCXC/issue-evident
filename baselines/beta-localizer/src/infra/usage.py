"""代码暴露采用固定词法计数，模型 token 采用实际响应计数。"""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
import re
from time import monotonic
from typing import Any
from contracts import CodeView

TOKEN_PATTERN = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*|\d+|[\u4e00-\u9fff]|[^\w\s]", re.UNICODE)


def estimate_tokens(text: str) -> int:
    return len(TOKEN_PATTERN.findall(text))


def lexical_words(text: str) -> frozenset[str]:
    words = set()
    for identifier in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        words.add(identifier.lower())
        pieces = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", identifier).replace("_", " ").split()
        words.update(piece.lower() for piece in pieces if piece)
    return frozenset(words)


@dataclass
class UsageLedger:
    counts: Counter = field(default_factory=Counter)
    stage_tokens: Counter = field(default_factory=Counter)
    started: float = field(default_factory=monotonic)
    requests: list[dict[str, Any]] = field(default_factory=list)
    stage_seconds: Counter = field(default_factory=Counter)
    stage_elapsed_seconds: Counter = field(default_factory=Counter)
    stage_calls: Counter = field(default_factory=Counter)
    _timers: list[dict[str, Any]] = field(default_factory=list)
    _lines: dict[tuple[str, str, str, int], int] = field(default_factory=dict)
    _indexed: set[tuple[str, str]] = field(default_factory=set)

    @property
    def inspected_tokens(self) -> int:
        return self.counts["inspected_tokens"]

    @property
    def elapsed(self) -> float:
        return monotonic() - self.started

    @contextmanager
    def measure(self, stage: str):
        """同时保存包含子阶段的耗时和扣除子阶段的耗时，避免重复相加。"""
        frame = {"stage": stage, "started": monotonic(), "children": 0.0}
        self._timers.append(frame)
        try:
            yield
        finally:
            elapsed = max(0.0, monotonic() - frame["started"])
            self._timers.pop()
            self.stage_calls[stage] += 1
            self.stage_elapsed_seconds[stage] += elapsed
            self.stage_seconds[stage] += max(0.0, elapsed - frame["children"])
            if self._timers:
                self._timers[-1]["children"] += elapsed

    def novel_tokens(self, snapshot: str, version: str, path: str, line: int, text: str) -> int:
        return 0 if (snapshot, version, path, line) in self._lines else estimate_tokens(text)

    def expose(self, view: CodeView, stage: str) -> None:
        amount = 0
        for number, text in enumerate(view.text.splitlines(), view.start_line):
            key = (view.snapshot_id, view.file_version_id, view.path, number)
            tokens = estimate_tokens(text)
            amount += tokens
            if key not in self._lines:
                self._lines[key] = tokens
                self.counts["inspected_tokens"] += tokens
        self.stage_tokens[stage] += amount
        self.counts["code_views"] += 1

    def index_code(self, version: str, parser: str, content: str) -> None:
        key = (version, parser)
        if key not in self._indexed:
            self._indexed.add(key)
            self.counts["analysis_tokens"] += estimate_tokens(content)
            self.counts["parsed_files"] += 1

    def model_request(self, kind: str, model: str, samples: int, attempt: int) -> int:
        row = {"kind": kind, "model": model, "samples": samples, "attempt": attempt,
               "status": "running", "input_tokens": None, "output_tokens": None, "generations": None,
               "started_offset_seconds": self.elapsed, "elapsed_seconds": None}
        self.requests.append(row)
        self.counts[f"{kind}_requests"] += 1
        self.counts[f"{kind}_samples"] += samples
        return len(self.requests) - 1

    def logical_request(self, kind: str, stage: str = "search") -> None:
        """登记一次**逻辑上**发生的模型请求，无论它是否命中共享响应缓存。

        用户 2026-11-01 的硬要求：缓存能省真实费用，但论文里的资源成本不能因为命中
        缓存就记为零。若 C2 逻辑上要 30 次请求、其中 20 次走缓存，仍按 30 次计成本，
        否则实验基础设施本身会改写方法的成本比较。

        因此 `{kind}_requests` 只统计**真实付费调用**，
        `{kind}_logical_requests` 统计**无缓存时本应发生的调用**；
        对照实验一律用逻辑计数报成本。
        """
        self.counts[f"{kind}_logical_requests"] += 1
        self.counts[f"logical_requests_{stage}"] += 1

    def finish_request(self, number: int) -> None:
        row = self.requests[number]
        row["elapsed_seconds"] = round(max(0.0, self.elapsed - row["started_offset_seconds"]), 6)

    def summary(self) -> dict[str, Any]:
        counters = dict(self.counts)
        for key in ("inspected_tokens", "analysis_tokens", "generative_requests",
                    "generative_samples", "discriminative_requests", "discriminative_samples",
                    "embedding_requests", "embedding_samples"):
            counters.setdefault(key, 0)
        return {**counters, "stage_code_tokens": dict(self.stage_tokens),
                "requests": [dict(row) for row in self.requests],
                "latency_seconds": round(self.elapsed, 6),
                "timing_protocol": "exclusive-stages-v1",
                "stage_seconds": {key: round(value, 6) for key, value in self.stage_seconds.items()},
                "stage_elapsed_seconds": {key: round(value, 6) for key, value in self.stage_elapsed_seconds.items()},
                "stage_calls": dict(self.stage_calls),
                "timing_open_stages": len(self._timers),
                "latency_scope": "task_with_lazy_preparation",
                "code_token_measure": "lexical-v1"}
