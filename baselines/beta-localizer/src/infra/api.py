"""各模型角色分别配置 API 提供商，共用 HTTP 调用与用量接口。"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
import json
import math
import os
from pathlib import Path
import re
import threading
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from contracts import identity
from infra.models import ExecutionBlocked, ModelResponse, ModelRunner

ApiTransport = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]
ENV_ENTRY = re.compile(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")
ROLE_CONFIG = {
    "generative": ("llm", "/chat/completions"),
    "embedding": ("embedding", "/embeddings"),
    "discriminative": ("rerank", "/rerank"),
}
# 默认三个模型由用户限定。提供商目录、进程环境或独立env均不构成新增授权。
AUTHORIZED_MODELS = {
    "generative": "THUDM/GLM-4-9B-0414",
    "embedding": "BAAI/bge-m3",
    "discriminative": "BAAI/bge-reranker-v2-m3",
}
# 2026-10-19 用户明确授权：仅用于对比实验复现验证的方舟 DeepSeek-V4.1-Flash（Coding Plan 入口）。
# 2026-10-25 用户追加授权 economy 档位，用于八组基线 Lite 300 对照。
# 2026-10-26 用户授权项目自有小规模DeepSeek试验，思考low、并发1；默认生成模型仍不变。
# 2026-10-31 用户授权 Qwen/Qwen3-8B（硅基流动入口），用于 V×D 四组定位实验。
AUTHORIZED_ADDITIONAL_MODELS = {
    "generative": ("deepseek-v4.1-flash", "deepseek-v4-1-flash-260910",
                   "deepseek-v4.1-flash-economy", "Qwen/Qwen3-8B",
                   "deepseek-flash"),
    "embedding": (),
    "discriminative": (),
}
# 用户确认 economy 与标准 flash 为同一模型的快慢档；仅用于对照续跑复用校验。
MODEL_ALIASES = {frozenset(("deepseek-v4.1-flash-economy", "deepseek-v4.1-flash"))}
# 2026-10-31 用户要求：DeepSeek 系生成模型固定走方舟 Coding Plan 端点，不随 env 的
# LLM_BASE_URL 漂移。依据是 A0 冻结运行记录的 provider_id 55a3bf5171bb60a47847f6fd
# 恰好等于该地址的身份摘要；端点若随环境变化，四臂基线会悄悄换服务商而不报错。
# 按模型名前缀绑定：同一 env 里可以既有走方舟的 DeepSeek，也有走其他入口的通用模型。
# 凭据仍只从 env 读取，这里不放密钥。
PROVIDER_BASE_URLS = {"deepseek": "https://ark.cn-beijing.volces.com/api/coding/v3"}
# 2026-11-03 用户授权：改用 DeepSeek 官方端点（api.deepseek.com）的 deepseek-flash，
# 用于方案 A 的 60 题扩展诊断。理由：方舟 Coding Plan 订阅失效（InvalidSubscription），
# 用户确认「deepseek-flash」与方舟的 DeepSeek-V4.1-Flash 为同一模型的不同名称。
# 采用**精确模型名**绑定而非前缀匹配，避免影响仍然走方舟的 deepseek-v4.1-flash* 系列。
EXACT_PROVIDER_BASE_URLS = {"deepseek-flash": "https://api.deepseek.com"}


def authorized_models(kind: str) -> tuple[str, ...]:
    """返回某角色当前获授权的模型集合；默认模型永远排在第一项。"""
    if kind not in AUTHORIZED_MODELS:
        raise ValueError("未知的模型角色")
    return (AUTHORIZED_MODELS[kind],) + AUTHORIZED_ADDITIONAL_MODELS[kind]


def read_env(path: Path) -> dict[str, str]:
    values = {}
    if not path.exists():
        return values
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_ENTRY.fullmatch(line)
        if match is None:
            raise ValueError(f"env 第 {number} 行不是有效的键值配置")
        name, raw = match.groups()
        if raw.startswith(("'", '"')):
            quoted = re.fullmatch(r"(['\"])(.*)\1\s*(?:#.*)?", raw)
            if quoted is None:
                raise ValueError(f"env 第 {number} 行的引号不完整")
            value = quoted.group(2)
            if quoted.group(1) == '"':
                value = re.sub(r'\\([nrt"\\])',
                               lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1]), value)
        else:
            value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
        values[name] = value
    return values


@dataclass(frozen=True)
class ApiEndpoint:
    base_url: str = field(repr=False)
    api_keys: tuple[str, ...] = field(repr=False)
    model: str
    api_path: str
    timeout_seconds: float = 60.0
    max_retries: int = 2
    retry_delay: float = 1.0
    # 仅生成角色使用；none 表示关闭思考。由架构方舟的 reasoning_effort 档位控制。
    reasoning_effort: str | None = None
    # 仅生成角色使用；Qwen 系模型不认 reasoning_effort，必须用独立开关真正关闭思考。
    enable_thinking: bool | None = None
    # 仅生成角色使用；真实模型上下文窗口，缺省时由调用方使用 32768 的保守值。
    context_tokens: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", self.base_url.strip().rstrip("/"))
        object.__setattr__(self, "api_keys", tuple(dict.fromkeys(key.strip() for key in self.api_keys if key.strip())))
        object.__setattr__(self, "model", self.model.strip())
        if self.reasoning_effort not in (None, "none", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("生成推理档位只能是 none/minimal/low/medium/high/xhigh/max")
        if self.enable_thinking is not None and not isinstance(self.enable_thinking, bool):
            raise ValueError("思考开关必须为布尔值")
        if self.context_tokens is not None and (isinstance(self.context_tokens, bool)
                                                 or not isinstance(self.context_tokens, int)
                                                 or self.context_tokens <= 0):
            raise ValueError("模型上下文窗口必须是正整数")
        parsed = urlsplit(self.base_url)
        if self.base_url and (parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username
                             or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("模型提供商地址必须是没有凭据、查询串和片段的 HTTP API 地址")
        if any("\n" in key or "\r" in key for key in self.api_keys):
            raise ValueError("模型提供商 API Key 不能包含换行")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("模型提供商请求超时必须是大于零的有限数值")
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int) or self.max_retries < 0:
            raise ValueError("模型提供商重试次数必须是非负整数")
        if not math.isfinite(self.retry_delay) or self.retry_delay < 0:
            raise ValueError("模型提供商重试间隔必须是非负有限数值")
        if self.api_path.startswith("//") or not re.fullmatch(r"/[A-Za-z0-9_/-]+", self.api_path):
            raise ValueError("模型接口路径必须以单个斜杠开头")

    def require(self, role: str) -> None:
        prefix = role.upper()
        for valid, name in ((self.base_url, "BASE_URL"), (self.api_keys, "API_KEY"), (self.model, "MODEL")):
            if not valid:
                raise ValueError(f"env 缺少当前模型角色需要的 {prefix}_{name}")

    def metadata(self) -> dict[str, Any]:
        return {"configured": bool(self.base_url and self.api_keys and self.model),
                "provider_id": identity(self.base_url) if self.base_url else None,
                "model": self.model, "api_path": self.api_path, "timeout_seconds": self.timeout_seconds,
                "max_retries": self.max_retries, "retry_delay": self.retry_delay,
                "reasoning_effort": self.reasoning_effort,
                "enable_thinking": self.enable_thinking, "context_tokens": self.context_tokens}


@dataclass(frozen=True)
class ApiSettings:
    llm: ApiEndpoint = field(default_factory=lambda: ApiEndpoint("", (), "", "/chat/completions"))
    embedding: ApiEndpoint = field(default_factory=lambda: ApiEndpoint("", (), "", "/embeddings"))
    rerank: ApiEndpoint = field(default_factory=lambda: ApiEndpoint("", (), "", "/rerank"))

    @classmethod
    def from_env(cls, path: Path, environ: Mapping[str, str] | None = None) -> "ApiSettings":
        values = read_env(path)
        # 进程环境覆盖文件值，且不修改整个进程的环境或展开 shell 表达式。
        values.update(os.environ if environ is None else environ)
        endpoints = {}
        for role, default_path in ROLE_CONFIG.values():
            prefix = role.upper()
            key_prefix = prefix + "_API_KEY"
            key_names = [name for name in values if re.fullmatch(key_prefix + r"(?:_[1-9][0-9]*)?", name)]
            key_names.sort(key=lambda name: 0 if name == key_prefix else int(name.rsplit("_", 1)[1]))
            try:
                timeout = float(values.get(prefix + "_TIMEOUT_SECONDS", "60"))
                retries = int(values.get(prefix + "_MAX_RETRIES", "2"))
                delay = float(values.get(prefix + "_RETRY_DELAY", "1"))
                context = values.get(prefix + "_CONTEXT_TOKENS")
                context_tokens = int(context) if context else None
                thinking = values.get(prefix + "_ENABLE_THINKING")
            except (ValueError, TypeError):
                raise ValueError(f"env 中 {prefix} 的超时或重试配置格式不正确") from None
            if thinking is not None and thinking.strip().lower() not in ("true", "false"):
                raise ValueError(f"env 中 {prefix}_ENABLE_THINKING 只能是 true 或 false")
            endpoints[role] = ApiEndpoint(values.get(prefix + "_BASE_URL", ""),
                                          tuple(values[name] for name in key_names),
                                          values.get(prefix + "_MODEL", ""),
                                          values.get(prefix + "_API_PATH", default_path).strip(),
                                          timeout, retries, delay,
                                          reasoning_effort=values.get(prefix + "_REASONING_EFFORT") or None,
                                          enable_thinking=(None if thinking is None
                                                           else thinking.strip().lower() == "true"),
                                          context_tokens=context_tokens)
        endpoints = _apply_provider_routes(endpoints)
        return cls(**endpoints)

    def for_kind(self, kind: str) -> ApiEndpoint:
        if kind not in ROLE_CONFIG:
            raise ValueError("未知的模型 API 种类")
        role = ROLE_CONFIG[kind][0]
        endpoint = getattr(self, role)
        endpoint.require(role)
        return endpoint

    def model(self, kind: str) -> str:
        return self.for_kind(kind).model

    def endpoint(self, kind: str) -> str:
        endpoint = self.for_kind(kind)
        return endpoint.base_url + endpoint.api_path

    def model_id(self, kind: str) -> str:
        return self.model(kind) + "@api-" + identity(self.endpoint(kind))

    def metadata(self) -> dict[str, Any]:
        # 记录可复现的服务身份，不把密钥、完整地址或 env 正文写入实验产物。
        return {"transport": "api", "roles": {role: getattr(self, role).metadata()
                                               for role, _ in ROLE_CONFIG.values()}}


class ApiRequestError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False, *, diagnostics: dict[str, Any] | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.diagnostics = diagnostics or {}


def _credential_failure(error: "ApiRequestError") -> bool:
    """这次失败是否属于**账号级**故障，换一个 Key 可能解决。

    分成两类，**处理方式必须不同**：

    | 类别 | 含义 | 处理 |
    | --- | --- | --- |
    | `authentication` / `permission` / `balance` | Key 无效、无权限、余额不足 | **永久**拉黑 |
    | `rate_limit`（429） | 限流，Key 本身可用 | **仅本次**换 Key，不拉黑 |

    把 429 当永久失效是错的：实测 4 个 Key 中 3 个余额不足时，唯一可用 Key
    承担全部并发会频繁 429，若据此拉黑它，之后所有请求都会报"没有可用凭据"。
    这正是 2026-11-02 小模型实验里 142 个块批量失败的直接原因。
    """
    return error.diagnostics.get("category") in ("authentication", "permission",
                                                 "balance", "rate_limit")


def _permanent_credential_failure(error: "ApiRequestError") -> bool:
    """只有这三类才允许把 Key 永久拉黑；限流不算。"""
    return error.diagnostics.get("category") in ("authentication", "permission",
                                                 "balance")


def _http_error_diagnostics(error: HTTPError) -> dict[str, Any]:
    # 错误正文可能回显输入或凭据，只提取固定类别与整数业务码，不保存自由文本。
    try:
        body=json.loads(error.read(8192))
    except (ValueError,UnicodeDecodeError,OSError,TypeError,AttributeError):
        body={}
    data=body.get("error",body) if isinstance(body,dict) else {}
    if not isinstance(data,dict):data={}
    message=str(data.get("message","")).lower()
    category={401:"authentication",402:"balance",403:"permission",408:"timeout",429:"rate_limit"}.get(error.code,"http_error")
    if re.search(r"insufficient.*(?:balance|credit|quota)|(?:balance|credit).*insufficient|余额不足|欠费",message):
        category="balance"
    elif re.search(r"context.{0,30}(?:length|window|limit)|context_length|上下文|"
                   r"(?:input|prompt).{0,25}(?:token|length).{0,60}(?:exceed|limit|maximum)",message):category="context_length"
    elif "max_tokens" in message:category="max_output_tokens"
    elif "tool" in message and re.search(r"invalid|schema|parameter|unsupported",message):category="tool_schema"
    elif "message" in message and re.search(r"invalid|role|format",message):category="message_format"
    result={"http_status":error.code,"category":category}
    if type(data.get("code")) is int:result["provider_code"]=data["code"]
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 地址错误明确失败，避免凭据被重定向至其他服务。
        return None


def _require_authorized_model(model: str, kind: str | None = None) -> None:
    allowed = (authorized_models(kind) if kind is not None
               else tuple(item for role in AUTHORIZED_MODELS for item in authorized_models(role)))
    if model not in allowed:
        raise ApiRequestError("模型不在用户授权名单中，已在联网前拒绝")


def _apply_provider_routes(endpoints: dict[str, ApiEndpoint]) -> dict[str, ApiEndpoint]:
    """把 DeepSeek 系生成模型钉到方舟端点。

    env 里的 `LLM_BASE_URL` 一旦被改成别的服务商，模型名仍在授权名单里、调用也不会报错，
    却已经在另一个提供方上跑——A0 基线就曾因此被悄悄换掉。这里按模型名前缀匹配：
    命中的模型使用固定地址；env 显式写了别的地址就直接失败，而不是静默覆盖。
    未命中前缀的模型（如通用 Qwen）保持 env 配置不变。

    2026-11-03 起支持**精确模型名**绑定，优先于前缀匹配：`deepseek-flash` 走
    官方端点，其余 `deepseek*` 仍走方舟，两者互不影响。
    """
    routed = dict(endpoints)
    # endpoints 的键是 ROLE_CONFIG 里的角色名（llm/embedding/rerank），不是模型种类名。
    endpoint = routed.get("llm")
    if endpoint is None:
        return routed
    # 精确匹配优先：避免 deepseek-flash 被 "deepseek" 前缀规则劫持到方舟。
    exact = EXACT_PROVIDER_BASE_URLS.get(endpoint.model)
    if exact is not None:
        if endpoint.base_url and endpoint.base_url != exact:
            raise ValueError(
                f"env 的 LLM_BASE_URL 与 {endpoint.model} 的固定提供方不一致；"
                f"该模型只允许走 {exact}")
        if not endpoint.base_url:
            routed["llm"] = replace(endpoint, base_url=exact)
        return routed
    for prefix, base_url in PROVIDER_BASE_URLS.items():
        if not endpoint.model.startswith(prefix):
            continue
        if endpoint.base_url and endpoint.base_url != base_url:
            raise ValueError(
                f"env 的 LLM_BASE_URL 与 {endpoint.model} 的固定提供方不一致；"
                f"该模型只允许走 {base_url}")
        if not endpoint.base_url:
            routed["llm"] = replace(endpoint, base_url=base_url)
    return routed


def http_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    _require_authorized_model(payload.get("model"))
    request = Request(url, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                      headers=headers, method="POST")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            body = response.read()
    except HTTPError as error:
        code = error.code
        diagnostics = _http_error_diagnostics(error)
        error.close()
        raise ApiRequestError(f"模型 API 返回 HTTP {code}", code in (408, 429) or code >= 500,
                              diagnostics=diagnostics) from None
    except (URLError, TimeoutError, OSError):
        raise ApiRequestError("模型 API 网络请求失败或超时", True) from None
    try:
        value = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise ApiRequestError("模型 API 没有返回有效 JSON") from None
    if not isinstance(value, dict):
        raise ApiRequestError("模型 API 顶层响应必须是 JSON 对象")
    return value


def _usage(value: dict[str, Any], output: bool) -> tuple[int | None, int | None]:
    usage = value.get("usage") or {}
    if not isinstance(usage, dict):
        raise ApiRequestError("模型 API 用量字段格式错误")
    inputs = usage.get("prompt_tokens", usage.get("input_tokens"))
    if inputs is None and not output:
        inputs = usage.get("total_tokens")
    outputs = usage.get("completion_tokens", usage.get("output_tokens")) if output else 0
    for item in (inputs, outputs):
        if item is not None and (isinstance(item, bool) or not isinstance(item, int) or item < 0):
            raise ApiRequestError("模型 API token 用量必须是非负整数")
    return inputs, outputs


def _retry_after(error: "ApiRequestError") -> float:
    """从 429 响应里取服务端建议的等待时间；没有就给上限内的指数退避。"""
    for name in ("retry_after", "retry_after_seconds"):
        value = error.diagnostics.get(name)
        if isinstance(value, (int, float)) and value > 0:
            return min(float(value), 60.0)
    return 5.0


class CredentialBlocked(ExecutionBlocked):
    """所有凭据都暂时不可用。**这不是任务失败，而是运行阻断。**

    执行器应当捕获它、保存进度并停止领取新任务，
    而不是把剩余任务批量标记为模型失败（2026-11-02 的 142 块批量失败即此）。
    """


class _RateLimiter:
    """全局请求速率控制：限制**每秒请求数**，不只是限制并发。

    为什么必须限速而不只是限并发：2026-11-02 实测只有 1 个可用凭据时，
    并发 4 会稳定触发 429。限制并发数并不能防止"4 个线程在 1 秒内各发 1 条"，
    而服务端限流看的是速率。这里用最小间隔 + 429 后的冷却期来约束。

    所有 `ModelAPI` 实例共享同一个限速器（凭据与配额是账号级的）。
    """

    def __init__(self, min_interval: float = 0.0):
        self.min_interval = max(0.0, min_interval)
        self._next_allowed = 0.0
        self._cooldown_until = 0.0
        self._lock = threading.Lock()
        self.counters = {"waits": 0, "cooldown_hits": 0, "cooldowns": 0}

    def acquire(self) -> None:
        """阻塞直到允许发下一个请求；期间可能等待冷却期。"""
        import time
        while True:
            with self._lock:
                now = time.monotonic()
                target = max(self._next_allowed, self._cooldown_until)
                if now >= target:
                    self._next_allowed = now + self.min_interval
                    return
                wait = target - now
                self.counters["waits"] += 1
            time.sleep(min(wait, 1.0))

    def cooldown(self, seconds: float) -> None:
        """收到 429 后进入冷却，期间所有请求排队等待。"""
        import time
        with self._lock:
            until = time.monotonic() + max(0.0, seconds)
            if until > self._cooldown_until:
                self._cooldown_until = until
                self.counters["cooldowns"] += 1


class ModelAPI:
    # 进程级共享的失效凭据表。**必须跨实例共享**：
    # `Localizer` 每道题都会新建一个 `ModelAPI`，若失效记录挂在实例上，
    # 每题开头都会重新撞上那几个余额不足的 Key。
    _shared_dead_keys: dict[str, set[str]] = {kind: set() for kind in ROLE_CONFIG}
    _shared_lock = threading.Lock()
    # 全局限速器：按角色分开（生成、embedding、rerank 的配额通常不同）。
    _shared_limiters: dict[str, _RateLimiter] = {
        kind: _RateLimiter() for kind in ROLE_CONFIG}
    _limiter_configured: set[str] = set()

    def __init__(self, settings: ApiSettings, runner: ModelRunner,
                 transport: ApiTransport | None = None):
        self.settings, self.runner = settings, runner
        self.transport = transport if transport is not None else http_json
        self._key_indices = {kind: 0 for kind in ROLE_CONFIG}
        self._dead_keys = ModelAPI._shared_dead_keys

    def _invoke(self, kind: str, payload: dict[str, Any], samples: int,
                decode: Callable[[dict[str, Any]], ModelResponse], result_format: str | None = None,
                sample_key: str | None = None) -> ModelResponse:
        model_id = self.settings.model_id(kind)
        endpoint = self.settings.for_kind(kind)
        if self.transport is http_json:
            # 在缓存、重试和真实请求记账之前阻止越权；模拟传输可使用测试模型。
            _require_authorized_model(endpoint.model, kind)
        body = {**payload, "model": self.settings.model(kind)}
        if kind == "generative" and endpoint.reasoning_effort:
            # 用户要求把方舟 DeepSeek 的思考长度压到最低；非方舟接口不发送该字段。
            body["reasoning_effort"] = endpoint.reasoning_effort
        if kind == "generative" and endpoint.enable_thinking is not None:
            # Qwen 系模型只认这个独立开关：实测 reasoning_effort=low 仍会产生思考 token，
            # 只有 enable_thinking=false 才真正关闭。两者由 env 分别声明，互不替代。
            body["enable_thinking"] = endpoint.enable_thinking

        def request() -> ModelResponse:
            """发一次真实请求；凭据级故障时在本调用内换 Key 继续。

            为什么不依赖外层 `ModelRunner` 的重试：外层重试受 `retryable` 控制，
            而 402（余额不足）被明确判为**不可重试**——同一 Key 重试必然再失败。
            但在多 Key 账号下，换一个 Key 往往立刻成功。
            因此换 Key 属于**传输层内部细节**，在本次请求内解决。

            **429 与 402 必须区别对待**：
            - 402/401/403 是**账号级**故障，该 Key 永久不可用；
            - 429 是**速率**问题，Key 仍然有效，只应等待后重试，绝不能拉黑。
            """
            dead = self._dead_keys[kind]
            keys = endpoint.api_keys
            with ModelAPI._shared_lock:
                alive = [key for key in keys if key not in dead]
            if not alive:
                # **阻断而非失败**：所有凭据都不可用时，任务必须暂停并保存进度。
                raise CredentialBlocked(
                    f"所有 {kind} 凭据均不可用（共 {len(keys)} 个，已全部标记失效）")
            last: ApiRequestError | None = None
            attempted: set[str] = set()
            rate_limited: set[str] = set()
            for _ in range(len(alive)):
                with ModelAPI._shared_lock:
                    key = alive[self._key_indices[kind] % len(alive)]
                    self._key_indices[kind] += 1
                if key in attempted:
                    continue
                attempted.add(key)
                # 全局速率控制：限并发不够，必须限速率。
                self._limiter(kind).acquire()
                headers = {"Authorization": "Bearer " + key,
                           "Content-Type": "application/json",
                           "Accept": "application/json"}
                try:
                    value = self.transport(self.settings.endpoint(kind), body, headers,
                                           endpoint.timeout_seconds)
                except ApiRequestError as error:
                    if not _credential_failure(error):
                        raise
                    if _permanent_credential_failure(error):
                        # 余额/鉴权：该 Key 永久不可用。
                        with ModelAPI._shared_lock:
                            dead.add(key)
                    else:
                        # 429：只记录这次被限流，Key 保持可用，进入冷却。
                        rate_limited.add(key)
                        self._limiter(kind).cooldown(_retry_after(error))
                    last = error
                    continue
                except (TimeoutError, OSError):
                    raise ApiRequestError("模型 API 网络请求失败或超时", True) from None
                except Exception:
                    raise ApiRequestError("模型 API 传输适配失败") from None
                if not isinstance(value, dict):
                    raise ApiRequestError("模型 API 顶层响应必须是 JSON 对象")
                try:
                    return decode(value)
                except ApiRequestError:
                    raise
                except Exception:
                    raise ApiRequestError("模型 API 响应字段不符合当前接口") from None
            if last is not None:
                # 若这一轮全是 429，说明是速率问题而不是凭据问题：
                # 标记为可重试，让外层按退避重试，而不是判为永久失败。
                if rate_limited and rate_limited == attempted:
                    raise ApiRequestError("模型 API 持续限流（HTTP 429）", True) from last
                raise last
            raise ApiRequestError("模型 API 没有可用凭据", True)

        cache_payload = body if result_format is None else {"request": body, "response_format": result_format}
        if sample_key is not None:
            cache_payload = {"request": body, "response_format": result_format, "sample_key": sample_key}
        return self.runner.invoke(kind, model_id, cache_payload, request, samples=samples,
                                  max_retries=endpoint.max_retries,
                                  retryable=lambda error: isinstance(error, ApiRequestError) and error.retryable,
                                  retry_delay=endpoint.retry_delay)

    @classmethod
    def _limiter(cls, kind: str) -> _RateLimiter:
        limiter = cls._shared_limiters[kind]
        if kind not in cls._limiter_configured:
            with cls._shared_lock:
                if kind not in cls._limiter_configured:
                    # 默认每个角色最小间隔 0.35 秒（约 2.8 请求/秒）。
                    # 只有一个可用凭据时这个速率足以避免持续 429。
                    limiter.min_interval = cls._default_interval()
                    cls._limiter_configured.add(kind)
        return limiter

    @staticmethod
    def _default_interval() -> float:
        import os
        raw = os.environ.get("LLM_MIN_INTERVAL_SECONDS")
        if raw:
            try:
                value = float(raw)
                if value >= 0:
                    return value
            except ValueError:
                pass
        return 0.35

    def chat(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
             temperature: float | None = None) -> ModelResponse:
        if not messages:
            raise ValueError("聊天 API 至少需要一条消息")

        def decode(value: dict[str, Any]) -> ModelResponse:
            choices = value["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ApiRequestError("聊天 API 必须返回一份生成结果")
            content = choices[0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ApiRequestError("聊天 API 返回了空文本或不支持的消息格式", content is None or isinstance(content,str) and not content.strip())
            inputs, outputs = _usage(value, True)
            return ModelResponse(content, inputs, outputs, 1)

        payload = self._chat_payload(messages, max_tokens, temperature)
        return self._invoke("generative", payload, 1, decode, "text-v1")

    @staticmethod
    def _chat_payload(messages: list[dict[str, Any]], max_tokens: int | None,
                      temperature: float | None) -> dict[str, Any]:
        if not messages:
            raise ValueError("聊天 API 至少需要一条消息")
        payload: dict[str, Any] = {"messages": messages}
        if max_tokens is not None:
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
                raise ValueError("生成 token 上限必须是正整数")
            payload["max_tokens"] = max_tokens
        if temperature is not None:
            if isinstance(temperature, bool) or not isinstance(temperature, (float, int)) or not 0 <= temperature <= 2:
                raise ValueError("生成温度必须在 0 到 2 之间")
            payload["temperature"] = temperature
        return payload

    def complete(self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None,
                 max_tokens: int | None = None, temperature: float | None = None,
                 accept_truncated: bool = False, sample_key: str | None = None,
                 stop: str | list[str] | None = None, tool_choice: str | dict[str, Any] | None = None,
                 parallel_tool_calls: bool | None = None, top_p: float | None = None,
                 repetition_penalty: float | None = None,
                 response_format: dict[str, str] | None = None,
                 allow_empty_tool_message: bool = False) -> ModelResponse:
        """保留原生工具调用消息；工具执行和参数检查仍由调用方负责。"""
        if sample_key is not None and (not isinstance(sample_key, str) or not sample_key):
            raise ValueError('生成采样缓存标识必须是非空字符串')
        if not isinstance(allow_empty_tool_message,bool) or allow_empty_tool_message and not tools:
            raise ValueError("空白消息透传只允许显式启用的原生工具调用")
        payload = self._chat_payload(messages, max_tokens, temperature)
        if response_format is not None:
            if (not isinstance(response_format,dict) or set(response_format)!={"type"}
                    or response_format["type"] not in ("text","json_object")):
                raise ValueError("输出格式必须为 text 或 json_object 类型的对象")
            payload["response_format"]=dict(response_format)
        for name, value in (("top_p", top_p), ("repetition_penalty", repetition_penalty)):
            if value is not None:
                if (isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value)
                        or value <= 0 or name == "top_p" and value > 1):
                    raise ValueError("生成采样参数无效：" + name)
                payload[name] = value
        if tools:
            payload["tools"] = tools
        if stop is not None:
            values = [stop] if isinstance(stop, str) else stop
            if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v for v in values):
                raise ValueError("停止词必须是非空字符串或非空字符串列表")
            payload["stop"] = stop
        if tool_choice is not None:
            if not tools:
                raise ValueError("指定工具选择方式时必须同时提供工具")
            if isinstance(tool_choice, str):
                if tool_choice not in ("auto", "none", "required"):
                    raise ValueError("工具选择方式无效")
            elif isinstance(tool_choice, dict):
                declared = {t.get("function", {}).get("name") for t in tools}
                if (tool_choice.get("type") != "function"
                        or tool_choice.get("function", {}).get("name") not in declared):
                    raise ValueError("指定工具不在声明清单中")
            else:
                raise ValueError("工具选择方式必须是字符串或工具描述")
            payload["tool_choice"] = tool_choice
        if parallel_tool_calls is not None:
            if not isinstance(parallel_tool_calls, bool) or not tools:
                raise ValueError("并行工具选项必须与工具一起提供布尔值")
            payload["parallel_tool_calls"] = parallel_tool_calls

        def decode(value: dict[str, Any]) -> ModelResponse:
            choices = value["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ApiRequestError("聊天 API 必须返回一份生成结果")
            choice = choices[0]
            if choice.get("finish_reason") == "length" and not accept_truncated:
                raise ApiRequestError("聊天 API 输出达到上限，未得到完整消息")
            message = choice["message"]
            content, calls = message.get("content"), message.get("tool_calls") or []
            if content is not None and not isinstance(content, str):
                raise ApiRequestError("聊天 API 返回了不支持的文本格式")
            if not isinstance(calls, list) or (not calls and not (content or "").strip() and not allow_empty_tool_message):
                raise ApiRequestError("聊天 API 未返回文本或工具调用",True)
            ids = set()
            for call in calls:
                function = call.get("function", {})
                if (call.get("type") != "function" or not isinstance(call.get("id"), str)
                        or not call["id"] or call["id"] in ids
                        or not isinstance(function.get("name"), str) or not function["name"]
                        or not isinstance(function.get("arguments"), str)):
                    raise ApiRequestError("聊天 API 工具调用字段不完整或 ID 重复")
                ids.add(call["id"])
            result = {"role": "assistant", "content": content}
            if calls:
                result["tool_calls"] = calls
            inputs, outputs = _usage(value, True)
            return ModelResponse(result, inputs, outputs, 1)

        result_format="message-v1-partial" if accept_truncated else "message-v1"
        if allow_empty_tool_message:result_format+="-empty-tool"
        return self._invoke("generative", payload, 1, decode,result_format,sample_key)

    def embed(self, texts: list[str]) -> ModelResponse:
        if not texts or any(not isinstance(text, str) or not text for text in texts):
            raise ValueError("embedding 输入必须是非空字符串列表")

        def decode(value: dict[str, Any]) -> ModelResponse:
            vectors = self._indexed(value["data"], "embedding", len(texts))
            if any(not isinstance(vector, list) or not vector for vector in vectors):
                raise ApiRequestError("embedding API 返回了空向量或错误格式")
            if len({len(vector) for vector in vectors}) != 1:
                raise ApiRequestError("embedding API 返回的向量维度不一致")
            if any(isinstance(number, bool) or not isinstance(number, (float, int)) or not math.isfinite(number)
                   for vector in vectors for number in vector):
                raise ApiRequestError("embedding API 向量必须由有限数值组成")
            inputs, outputs = _usage(value, False)
            return ModelResponse(vectors, inputs, outputs)

        return self._invoke("embedding", {"input": texts, "encoding_format": "float"}, len(texts), decode)

    def rerank(self, query: str, documents: list[str]) -> ModelResponse:
        if not isinstance(query, str) or not query.strip() or not documents or any(
                not isinstance(document, str) or not document for document in documents):
            raise ValueError("rerank 必须提供查询及非空文档列表")

        def decode(value: dict[str, Any]) -> ModelResponse:
            scores = self._indexed(value["results"], "relevance_score", len(documents))
            if any(isinstance(score, bool) or not isinstance(score, (float, int)) or not math.isfinite(score)
                   or not 0 <= score <= 1 for score in scores):
                raise ApiRequestError("rerank API 分数必须是 [0,1] 内的有限数值")
            inputs, outputs = _usage(value, False)
            return ModelResponse([float(score) for score in scores], inputs, outputs)

        return self._invoke("discriminative", {"query": query, "documents": documents,
                                              "top_n": len(documents)}, len(documents), decode)

    @staticmethod
    def _indexed(rows: Any, name: str, count: int) -> list[Any]:
        if not isinstance(rows, list) or len(rows) != count:
            raise ApiRequestError("模型 API 返回的样本数量不匹配")
        result: list[Any] = [None] * count
        seen = set()
        for row in rows:
            index = row["index"]
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count or index in seen:
                raise ApiRequestError("模型 API 返回的样本索引缺失、重复或越界")
            result[index] = row[name]
            seen.add(index)
        return result
