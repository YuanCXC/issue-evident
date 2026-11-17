"""有容量边界的共享缓存；业务模块负责完整输入身份。

本模块承载两项实验基础设施的核心保证：

1. **并发安全**：多个线程/进程同时读写同一缓存条目不会损坏数据，
   相同请求同时到达只触发一次真实生成（请求级去重）。
2. **可核验**：除响应本身外，还记录请求摘要、响应摘要、写入时间与来源，
   供离线核对"同一响应池内相同请求是否返回相同响应"。

第 2 点是 2026-11-02 事故的直接教训：两个方案最终排名相同，
**不等于**它们共享了相同的模型响应；必须用摘要核验。
"""

from collections import OrderedDict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
from typing import Any


class MemoryCache:
    def __init__(self, capacity: int = 2048):
        if capacity <= 0:
            raise ValueError("缓存容量必须大于零")
        self.capacity = capacity
        self._values: OrderedDict[tuple[str, str], Any] = OrderedDict()

    def get(self, namespace: str, key: str) -> Any | None:
        full_key = (namespace, key)
        if full_key not in self._values:
            return None
        self._values.move_to_end(full_key)
        return self._values[full_key]

    def put(self, namespace: str, key: str, value: Any) -> None:
        full_key = (namespace, key)
        self._values[full_key] = value
        self._values.move_to_end(full_key)
        while len(self._values) > self.capacity:
            self._values.popitem(last=False)

    def fork(self) -> "MemoryCache":
        """缓存值按只读约定共享，容量与访问顺序独立，避免对照两臂相互挤出。"""
        branch = MemoryCache(self.capacity)
        branch._values = self._values.copy()
        return branch


def _serialize(value: Any) -> Any:
    """只处理共享命名空间里实际会出现的类型：`ModelResponse`。

    共享范围限定在 `model` 命名空间。其他类型一旦出现就明确报错，
    而不是静默转换——缓存内容错了比缓存未命中危险得多。
    """
    from infra.models import ModelResponse

    if isinstance(value, ModelResponse):
        return {"__kind__": "ModelResponse", "value": value.value,
                "input_tokens": value.input_tokens, "output_tokens": value.output_tokens,
                "generations": value.generations}
    raise TypeError(f"磁盘共享缓存不支持这种值类型：{type(value).__name__}")


def _deserialize(value: Any) -> Any:
    from infra.models import ModelResponse

    if isinstance(value, dict) and value.get("__kind__") == "ModelResponse":
        return ModelResponse(value["value"], value["input_tokens"],
                             value["output_tokens"], value["generations"])
    raise ValueError("磁盘共享缓存的内容不是可识别的响应类型")


def _digest(value: Any) -> str:
    """稳定的内容摘要，用于离线核对请求/响应是否逐字相同。"""
    from hashlib import sha256
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return sha256(text.encode("utf-8")).hexdigest()[:24]


class _InflightRegistry:
    """进程内的"正在进行中的键"表，用于**请求级去重**。

    为什么需要：若四个线程同时请求同一 (池, 键)，它们都会 miss、都会发起真实调用，
    先落盘的决定其余看到的响应——这是 2026-11-02 共享池被破坏的机制。
    这里让第一个到达者持有该键的所有权，其余线程等待它的结果。
    """

    def __init__(self):
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()

    @contextmanager
    def claim(self, token: tuple[str, str]):
        with self._guard:
            lock = self._locks.setdefault(token, threading.Lock())
        lock.acquire()
        try:
            yield
        finally:
            lock.release()
            # 不立即删除锁：保留可避免"删除瞬间另一线程拿到新锁"的竞态，
            # 数量上限由实验的键总数决定，不会无限增长。


class DiskCache:
    """把指定命名空间的值落盘，供跨进程、跨对照臂共享。

    **只共享 `model` 命名空间**。`files`/`units`/`file_payload` 是确定性的
    快照计算，跨臂重算不影响对照，而且其值含不能直接序列化的对象。

    **键必须由调用方保证是完整请求身份**。`ModelRunner` 传入的是
    `identity(kind, model_id, {"request": body, "response_format": ...})`，
    其中 `body` 含完整消息、`max_tokens`、`temperature`、`response_format`、
    `tools`、`reasoning_effort` 等。任何一处不同，键就不同。

    **只读基线 + 可写新增**：`readonly` 里的池永不写入，新响应只进 `root`。
    这保证第一份与第二份响应池**互不污染**，也能事后核对命中来源。
    """

    # 进程级去重表：同一进程内多个线程共享。
    _inflight = _InflightRegistry()

    def __init__(self, root: str | Path, *, readonly: tuple[str | Path, ...] = (),
                 shared: tuple[str, ...] = ("model",), capacity: int = 2048,
                 pool_label: str | None = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.readonly = tuple(Path(item) for item in readonly)
        self.shared = frozenset(shared)
        self.memory = MemoryCache(capacity)
        self.pool_label = pool_label or self.root.name
        self.counters = {"hits_baseline": 0, "hits_new": 0, "misses": 0,
                         "writes": 0, "writes_failed": 0, "deduplicated": 0}
        self._sources: dict[str, str] = {}
        self._lock = threading.Lock()

    def _path(self, root: Path, namespace: str, key: str) -> Path:
        # 按前两位分子目录：单目录上万文件在部分文件系统上会明显变慢。
        bucket = key[:2] if len(key) >= 2 else "00"
        return root / namespace / bucket / f"{key}.json"

    def _meta_path(self, root: Path, namespace: str, key: str) -> Path:
        bucket = key[:2] if len(key) >= 2 else "00"
        return root / namespace / bucket / f"{key}.meta.json"

    # ---- 读

    def get(self, namespace: str, key: str) -> Any | None:
        if namespace not in self.shared:
            return self.memory.get(namespace, key)
        cached = self.memory.get(namespace, key)
        if cached is not None:
            return cached
        for base in self.readonly:
            path = self._path(base, namespace, key)
            if path.exists():
                value = _deserialize(json.loads(path.read_text(encoding="utf-8")))
                self.memory.put(namespace, key, value)
                with self._lock:
                    self._sources[key] = "baseline"
                    self.counters["hits_baseline"] += 1
                return value
        path = self._path(self.root, namespace, key)
        if path.exists():
            value = _deserialize(json.loads(path.read_text(encoding="utf-8")))
            self.memory.put(namespace, key, value)
            with self._lock:
                self._sources[key] = "new"
                self.counters["hits_new"] += 1
            return value
        with self._lock:
            self.counters["misses"] += 1
        return None

    def source_of(self, key: str) -> str | None:
        return self._sources.get(key)

    # ---- 写

    def put(self, namespace: str, key: str, value: Any) -> None:
        if namespace not in self.shared:
            self.memory.put(namespace, key, value)
            return
        self.memory.put(namespace, key, value)
        path = self._path(self.root, namespace, key)
        if path.exists():
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(_serialize(value), ensure_ascii=False)
            # 临时文件名必须同时含进程号与线程号；再叠加一个随机后缀，
            # 保证即使同一进程同一线程重入也不会共用临时文件。
            temporary = path.with_name(
                f"{path.stem}.{os.getpid()}.{threading.get_ident()}.{os.urandom(4).hex()}.tmp")
            temporary.write_text(payload, encoding="utf-8")
            # 原子替换：读者要么看到旧文件、要么看到完整新文件，绝不会读到半截。
            os.replace(temporary, path)
            self._write_meta(namespace, key, value, payload)
        except OSError:
            # 缓存只是**加速层**：写失败绝不能升级成任务失败，也不能丢结果。
            with self._lock:
                self.counters["writes_failed"] += 1
            return
        with self._lock:
            self.counters["writes"] += 1

    def _write_meta(self, namespace: str, key: str, value: Any, payload: str) -> None:
        """记录可核验的请求/响应摘要与来源池。

        离线审计需要它来回答："同一池内相同请求是否返回了相同响应"、
        "某响应是否被错误地从另一个池复用"。
        """
        meta = {"key": key, "pool": self.pool_label,
                "request_digest": key, "response_digest": _digest(payload),
                "written_at": _now()}
        meta_path = self._meta_path(self.root, namespace, key)
        try:
            temporary = meta_path.with_name(
                f"{meta_path.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, meta_path)
        except OSError:
            pass

    # ---- 请求级去重

    @classmethod
    @contextmanager
    def exclusive(cls, namespace: str, key: str):
        """同一 (命名空间, 键) 的**真实生成**在同一进程内串行。

        用法：调用方在 miss 之后、发起真实请求之前获取该上下文；
        获得锁后必须**重新检查缓存**，因为等待期间别的线程可能已经写入。

        这不是性能优化，而是正确性要求：并发下若四个线程各自生成，
        先落盘者决定其余看到的响应，共享池的前提就被破坏。
        """
        with cls._inflight.claim((namespace, key)):
            yield

    def fork(self) -> "DiskCache":
        branch = DiskCache(self.root, readonly=self.readonly, shared=tuple(self.shared),
                           capacity=self.memory.capacity, pool_label=self.pool_label)
        branch.memory = self.memory.fork()
        return branch


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
