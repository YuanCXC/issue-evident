"""统一登记真实请求；失败重试不会被合并成一次调用。"""

from dataclasses import dataclass
import math
from time import sleep
from typing import Any, Callable
from contracts import identity
from infra.cache import MemoryCache
from infra.usage import UsageLedger


class ModelFailure(RuntimeError):
    pass


class ExecutionBlocked(RuntimeError):
    """执行层阻断基类：**不是任务失败**，而是整个运行必须暂停。

    凭据耗尽属于这一类。上层（执行器）应捕获它、保存进度、停止领取新任务；
    绝不能把它当成单任务的模型失败，否则剩余任务会被批量标记失败且不再重试。
    """


@dataclass(frozen=True)
class ModelResponse:
    value: Any
    input_tokens: int | None = None
    output_tokens: int | None = None
    generations: int = 0


class ModelRunner:
    def __init__(self, usage: UsageLedger, cache: MemoryCache,
                 allow_generation: bool = False):
        self.usage, self.cache = usage, cache
        self.allow_generation = allow_generation

    def invoke(self, kind: str, model: str, payload: Any,
               request: Callable[[], ModelResponse], samples: int = 1,
               max_retries: int = 0,
               retryable: Callable[[Exception], bool] | None = None,
               retry_delay: float = 0.0) -> ModelResponse:
        if kind not in ("embedding", "discriminative", "generative"):
            raise ValueError("未知的模型推理种类")
        if kind == "generative" and not self.allow_generation:
            raise ModelFailure("当前运行禁止生成式模型调用及生成判断缓存复用")
        if samples <= 0 or max_retries < 0:
            raise ValueError("模型样本数和重试次数不合法")
        if not math.isfinite(retry_delay) or retry_delay < 0:
            raise ValueError("模型重试间隔必须是非负有限数值")
        self.usage.counts[f"{kind}_invocations"] += 1
        key = identity(kind, model, payload)
        # 逻辑请求先计：无论下面是否命中缓存，这一次"本应发生"的调用都要进成本账。
        self.usage.logical_request(kind)
        cached = self.cache.get("model", key)
        if cached is not None:
            self._count_hit(kind, key)
            return cached
        # 请求级去重：同一 (池, 键) 的**真实生成**串行化。
        # 并发下四个线程请求同一键时，若不串行，它们会各自发起真实调用、
        # 各自拿到不同响应，先落盘者决定其余看到的响应——共享池前提即被破坏
        # （2026-11-02 事故的直接机制）。
        exclusive = getattr(self.cache, "exclusive", None)
        if callable(exclusive):
            with exclusive("model", key):
                # 等待期间别的线程可能已经写入，必须重新检查。
                again = self.cache.get("model", key)
                if again is not None:
                    self._count_hit(kind, key, deduplicated=True)
                    return again
                return self._generate(kind, model, key, payload, request, samples,
                                      max_retries, retryable, retry_delay)
        return self._generate(kind, model, key, payload, request, samples,
                              max_retries, retryable, retry_delay)

    def _count_hit(self, kind: str, key: str, deduplicated: bool = False) -> None:
        self.usage.counts[f"{kind}_cache_hits"] += 1
        if deduplicated:
            self.usage.counts[f"{kind}_deduplicated"] += 1
        # 命中来源按**本次的键**查询，不用可变的"最近一次"状态：
        # 同一进程里会交错调用不同 kind 的 get，可变状态会被冲掉。
        reporter = getattr(self.cache, "source_of", None)
        source = reporter(key) if callable(reporter) else None
        if source == "baseline":
            self.usage.counts[f"{kind}_hits_from_baseline"] += 1
        elif source == "new":
            self.usage.counts[f"{kind}_hits_from_new"] += 1

    def _generate(self, kind: str, model: str, key: str, payload: Any,
                  request: Callable[[], ModelResponse], samples: int,
                  max_retries: int,
                  retryable: Callable[[Exception], bool] | None,
                  retry_delay: float) -> ModelResponse:
        for attempt in range(max_retries + 1):
            number = self.usage.model_request(kind, model, samples, attempt)
            try:
                with self.usage.measure(f"{kind}_model"):
                    try:
                        response = request()
                    finally:
                        self.usage.finish_request(number)
                if not isinstance(response, ModelResponse):
                    raise TypeError("模型适配器必须返回 ModelResponse")
                if (any(value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0)
                        for value in (response.input_tokens, response.output_tokens))
                        or isinstance(response.generations, bool) or not isinstance(response.generations, int)
                        or response.generations < 0):
                    raise ValueError("模型用量必须是非负整数")
                row = self.usage.requests[number]
                row.update(status="completed", input_tokens=response.input_tokens,
                           output_tokens=response.output_tokens, generations=response.generations)
                # 记录**完整请求身份与响应正文**，使本批次事后能重建只读共享响应池。
                # 没有这一步，共享响应实验只能在同一次进程内做，跨批次复用无从谈起
                # （上一轮正是因为 trace 只存 token 元数据而无法导出基线池）。
                # 只在生成式上记录：embedding/rerank 是确定性服务，共享它们没有意义。
                if kind == "generative":
                    row["cache_key"] = key
                    row["payload_sha256"] = identity(payload)
                    row["payload"] = payload
                    row["response"] = response.value
                self.cache.put("model", key, response)
                return response
            except Exception as error:
                # 执行层阻断必须原样上传，不能被包装成 ModelFailure：
                # 前者意味着"整个账号暂时不可用，应暂停并保存进度"，
                # 后者意味着"这个任务的模型调用失败了"。混为一谈会让执行器
                # 把剩余任务批量标记失败，而不是停下等待恢复。
                if isinstance(error, ExecutionBlocked):
                    self.usage.requests[number].update(status="blocked", error=str(error))
                    raise
                self.usage.requests[number].update(status="failed", error=str(error))
                self.usage.counts["model_failures"] += 1
                if attempt == max_retries or (retryable is not None and not retryable(error)):
                    raise ModelFailure(f"模型调用失败：{model}") from error
                if retry_delay:
                    with self.usage.measure("retry_wait"):
                        sleep(min(10.0, retry_delay * (2 ** attempt)))
        raise AssertionError("模型重试流程未正确结束")
