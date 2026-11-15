# -*- coding: utf-8 -*-
"""本工作区运行时桥接：不改作者源码，只替换其运行时绑定的模型角色。

替换点（均为作者模块内已绑定的名字，运行时直接改真实模块属性）：
1. agentless.util.model.make_model -> 用本工作区 .env 的 Qwen3-8B 构造作者 OpenAIChatDecoder
2. agentless.util.model.request_chatgpt_engine -> 受控版：显式 timeout、429 退避总上限
3. agentless.util.api_requests.request_chatgpt_engine -> 同上（双保险）
4. llama_index.embeddings.openai.OpenAIEmbedding -> SiliconflowEmbedding（bge-m3）
5. datasets.load_dataset -> 屏蔽，在线输入由本工作区白名单提供

作者源码字节级原样；本层只做连接，不重写任何定位逻辑。运行时不读 beta。
"""
from __future__ import annotations
import math
import os
import sys
import time
from contextlib import contextmanager
from functools import partial
from types import ModuleType
from urllib.parse import urlsplit

from ..config.paths import PATHS
from ..config.faithful import FAITHFUL
from .embedding_cache import open_cache


class RequestOutcomeUnknown(RuntimeError):
    """客户端未能确认服务端已结束该请求。"""


class RateLimitExhausted(RuntimeError):
    """服务端持续返回 HTTP 429。"""


def _limit_scope(message):
    return next((scope for scope in ("TPM", "RPM", "TPD", "RPD") if scope in message.upper()), None)


def _rate_limit_delay(attempt, scope, retry_after):
    backoff = min(60, 10 * 2 ** (attempt - 1))
    if scope == "TPM":
        backoff = max(65, backoff)
    try:
        wait_seconds = float(retry_after)
    except (TypeError, ValueError):
        return backoff
    return max(backoff, wait_seconds) if math.isfinite(wait_seconds) else backoff


def _request_chatgpt_engine(config, logger, base_url=None, max_retries=6, timeout=300, *,
                            ledger, enable_thinking=None):
    import openai

    if enable_thinking is not None:
        config = {**config, "extra_body": {
            **(config.get("extra_body") or {}), "enable_thinking": enable_thinking,
        }}
    request_timeout = openai.Timeout(timeout, connect=15)
    with openai.OpenAI(base_url=base_url, timeout=request_timeout, max_retries=0) as client:
        for attempt in range(1, max_retries + 1):
            start = time.monotonic()
            call = {
                "attempt": attempt,
                "status": "api_error",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "requested_max_tokens": config.get("max_tokens"),
                "rate_limited": False,
                "backoff_s": 0,
            }
            try:
                response = client.chat.completions.create(**config)
                usage = response.usage
                call["status"] = "ok"
                call["prompt_tokens"] = getattr(usage, "prompt_tokens", 0) or 0
                call["completion_tokens"] = getattr(usage, "completion_tokens", 0) or 0
                return response
            except openai.RateLimitError as exc:
                call["status"] = "rate_limited"
                call["rate_limited"] = True
                call["provider_code"] = exc.code
                call["limit_scope"] = _limit_scope(str(exc))
                if attempt == max_retries:
                    detail = f" {call['limit_scope']}" if call["limit_scope"] else ""
                    raise RateLimitExhausted(f"LLM 请求超过重试上限（429{detail} 限流未恢复）") from exc
                call["backoff_s"] = _rate_limit_delay(
                    attempt, call["limit_scope"], exc.response.headers.get("Retry-After"))
            except (openai.APIConnectionError, openai.InternalServerError) as exc:
                call["status"] = type(exc).__name__
                raise RequestOutcomeUnknown(
                    f"LLM 请求状态未确认（{call['status']}），已停止自动重试"
                ) from exc
            finally:
                call["latency_s"] = round(time.monotonic() - start, 3)
                ledger.append(call)

            delay = call["backoff_s"]
            print(f"[bridge] 429 backoff {delay}s ({attempt}/{max_retries})", flush=True)
            time.sleep(delay)
    raise ValueError("max_retries 必须大于 0")


def _request_embedding_batch(session, url, model, texts, ledger):
    import requests

    for attempt in range(1, 7):
        start = time.monotonic()
        call = {"attempt": attempt, "status": "api_error", "inputs": len(texts), "backoff_s": 0}
        try:
            with session.post(url, json={"model": model, "input": texts}, timeout=(15, 120)) as response:
                call["http_status"] = response.status_code
                if response.status_code == 429:
                    call["status"] = "rate_limited"
                    try:
                        details = response.json()
                    except ValueError:
                        details = {}
                    if not isinstance(details, dict):
                        details = {}
                    if isinstance(details.get("error"), dict):
                        details = details["error"]
                    call["provider_code"] = details.get("code")
                    call["limit_scope"] = _limit_scope(str(details.get("message", "")))
                    if attempt == 6:
                        raise RateLimitExhausted("embedding 请求超过重试上限（HTTP 429）")
                    call["backoff_s"] = _rate_limit_delay(
                        attempt, call["limit_scope"], response.headers.get("Retry-After"))
                else:
                    response.raise_for_status()
                    body = response.json()
                    indexed = sorted(body["data"], key=lambda item: item["index"])
                    if [item["index"] for item in indexed] != list(range(len(texts))):
                        raise ValueError("embedding 返回的向量索引与输入不一致")
                    call["status"] = "ok"
                    usage = body.get("usage") or {}
                    call["tokens"] = usage.get("total_tokens", usage.get("prompt_tokens"))
                    return [item["embedding"] for item in indexed]
        except (requests.Timeout, requests.ConnectionError) as exc:
            call["status"] = type(exc).__name__
            raise RequestOutcomeUnknown(f"embedding 请求状态未确认（{call['status']}）") from exc
        finally:
            call["latency_s"] = round(time.monotonic() - start, 3)
            ledger.append(call)
        delay = call["backoff_s"]
        print(f"[embedding] 429 backoff {delay}s ({attempt}/6)", flush=True)
        time.sleep(delay)


def load_env() -> dict:
    """只读本工作区 .env，不打印任何凭据值。"""
    out = {}
    p = PATHS.env_file
    if not p.exists():
        raise SystemExit("缺少本工作区 .env")
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip(chr(34)).strip(chr(39))
    return out


def install() -> dict:
    """把作者 import 的模型角色接到本工作区 .env。返回非敏感配置摘要。"""
    env = load_env()
    base_url = env.get("LLM_BASE_URL", "").rstrip("/")
    api_key = env.get("LLM_API_KEY", "")
    model = env.get("LLM_MODEL", FAITHFUL.llm_model)
    emb_base = env.get("EMBEDDING_BASE_URL", base_url).rstrip("/")
    emb_key = env.get("EMBEDDING_API_KEY", api_key)
    emb_model = env.get("EMBEDDING_MODEL", FAITHFUL.embedding_model)
    if not base_url or not api_key:
        raise SystemExit("本工作区 .env 缺少 LLM_BASE_URL / LLM_API_KEY")
    os.environ["OPENAI_BASE_URL"] = base_url
    os.environ["OPENAI_API_KEY"] = api_key

    import agentless.util.api_requests as api_mod
    import agentless.util.model as model_mod

    # 调用账本：每次真实 LLM 请求记录 prompt/completion tokens、延迟、429 次数。
    # reproduce_live.py 按题取增量写入 live_rows.jsonl，供效率指标使用。
    ledger = []
    def calls():
        return list(ledger)
    def drain():
        v = list(ledger); ledger.clear(); return v

    enable_thinking = None
    if urlsplit(base_url).hostname == "api.siliconflow.cn" and model == "Qwen/Qwen3-8B":
        enable_thinking = FAITHFUL.enable_thinking
    request_chatgpt_engine = partial(
        _request_chatgpt_engine, ledger=ledger, enable_thinking=enable_thinking)
    bridge_state = {"calls": calls, "drain": drain}
    api_mod._bridge_state = bridge_state
    model_mod._bridge_state = bridge_state

    # 作者 model.py 顶部 from ... import request_chatgpt_engine 已预绑定，
    # 必须改真实模块属性，否则 OpenAIChatDecoder.codegen 仍用旧函数。
    api_mod.request_chatgpt_engine = request_chatgpt_engine
    model_mod.request_chatgpt_engine = request_chatgpt_engine

    # make_model：仍返回作者 OpenAIChatDecoder，只固定成本工作区 .env 的模型。
    def make_model(model=None, model_name=None, backend=None, logger=None,
                   batch_size=1, max_tokens=1024, temperature=0.0):
        return model_mod.OpenAIChatDecoder(
            name=model or model_name or FAITHFUL.llm_model,
            logger=logger, batch_size=batch_size,
            max_new_tokens=max_tokens, temperature=temperature)
    model_mod.make_model = make_model

    # OpenAIEmbedding：作者 Index.py:260 用它建向量索引，替换为 siliconflow /embeddings。
    from llama_index.core.base.embeddings.base import BaseEmbedding
    import requests

    embedding_url = emb_base + "/embeddings"
    session = requests.Session()
    session.headers["Authorization"] = "Bearer " + emb_key
    embedding_ledger = []
    active_cache = None

    def drain_embedding():
        calls = embedding_ledger[:]
        embedding_ledger.clear()
        return calls

    @contextmanager
    def embedding_cache(path):
        nonlocal active_cache
        with open_cache(path, f"{embedding_url}\n{emb_model}\n") as cache:
            active_cache = cache
            try:
                yield
            finally:
                active_cache = None
                session.close()

    def fetch_embeddings(batch):
        return _request_embedding_batch(session, embedding_url, emb_model, batch, embedding_ledger)

    bridge_state.update(embedding_cache=embedding_cache, drain_embedding=drain_embedding)

    class SiliconflowEmbedding(BaseEmbedding):
        model_name: str = emb_model
        embed_batch_size: int = 16
        def _embed(self, texts):
            results = []
            for i in range(0, len(texts), self.embed_batch_size):
                batch = texts[i:i + self.embed_batch_size]
                vectors = active_cache.embed(batch, fetch_embeddings) if active_cache else fetch_embeddings(batch)
                results.extend(vectors)
            return results
        def _get_query_embedding(self, query): return self._embed([query])[0]
        def _get_text_embedding(self, text): return self._embed([text])[0]
        def _get_text_embeddings(self, texts): return self._embed(list(texts))
        async def _aget_query_embedding(self, q): return self._get_query_embedding(q)
        async def _aget_text_embedding(self, t): return self._get_text_embedding(t)
        async def _aget_text_embeddings(self, t): return self._get_text_embeddings(t)
    if "llama_index.embeddings" not in sys.modules:
        pm = ModuleType("llama_index.embeddings"); pm.__path__ = []
        sys.modules["llama_index.embeddings"] = pm
    em = ModuleType("llama_index.embeddings.openai")
    em.OpenAIEmbedding = SiliconflowEmbedding
    sys.modules["llama_index.embeddings.openai"] = em

    # datasets.load_dataset：本工作区白名单输入
    def load_dataset(name=None, split=None, **kw):
        raise RuntimeError("作者数据集加载已禁用；在线输入由本工作区白名单提供")
    d = ModuleType("datasets")
    d.load_dataset = load_dataset
    sys.modules["datasets"] = d

    return {"llm_model": model, "embedding_model": emb_model,
            "base_url": base_url, "emb_base_url": emb_base,
            "enable_thinking": enable_thinking,
            "_state": bridge_state}
