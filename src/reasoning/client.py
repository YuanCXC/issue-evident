"""模型调用客户端：单一出口、分类退避、用量记账。

## 三条硬约束

1. **只读 .env，不打印凭据。** 凭据缺失时抛错而非静默降级——
   静默降级会让「机制无效」与「接口没配」混为一谈。
2. **必须关推理。** Qwen3 默认开推理，开销可达 3.7 倍；
   enable_thinking=false 是唯一有效方式（reasoning_effort 在该服务上实测无效）。
3. **每次调用都记 usage。** 不记就等于把开销藏起来。

## 两类限流必须分开退避

  50601 / RPM  每秒请求数超限，恢复快（秒级）-> 基数 2s
  50602 / TPM  每分钟 token 超限，必须等滑动窗口滚过去 -> 60s 级

实测：背靠背连发 12 次 3400 token 请求，成功 1 次、失败 11 次；
滚动 60s 窗口内成功 token 峰值 3407；小请求能跑到 5797 token/min。
固定 15s 间隔是猜的，不可用。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple

from ..config.paths import PATHS
from ..config.settings import ModelSettings

BASE_BACKOFF = 2.0
MAX_BACKOFF = 60.0
TPM_BACKOFF = 60.0
RPM_CODES = ("50601",)
TPM_CODES = ("50602",)


class CallError(RuntimeError):
    """调用失败。**不得静默返回空**，否则机制无效与接口故障无法区分。"""


@dataclass
class CallUsage:
    """一次调用的用量。字段名与 API 返回一致，避免二次翻译出错。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0
    raw: Dict = field(default_factory=dict)

    def as_dict(self) -> Dict:
        return {"prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "reasoning_tokens": self.reasoning_tokens,
                "total_tokens": self.total_tokens}


def _load_env(path: Path = None) -> Dict[str, str]:
    """读 .env。**只读不写、不回显**。"""
    p = Path(path or PATHS.env_file)
    out: Dict[str, str] = {}
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


class LLMClient:
    """模型调用客户端。每题一个实例，账本挂在实例上。"""

    def __init__(self, settings: ModelSettings = None, env: Dict[str, str] = None):
        self.s = settings or ModelSettings()
        self.env = env if env is not None else _load_env()
        self.calls: list = []

        self.base_url = (self.env.get("LLM_BASE_URL") or "").rstrip("/")
        self.api_key = self.env.get("LLM_API_KEY") or ""
        self.model = self.env.get("LLM_MODEL") or ""
        self.api_path = self.env.get("LLM_API_PATH") or "/chat/completions"

    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def _require(self):
        missing = [k for k, v in (("LLM_BASE_URL", self.base_url),
                                  ("LLM_API_KEY", self.api_key),
                                  ("LLM_MODEL", self.model)) if not v]
        if missing:
            raise CallError("模型凭据缺失：%s（见 .env.example）"
                            % ", ".join(missing))

    def _payload(self, prompt: str, max_tokens: int) -> Dict:
        """请求体。**enable_thinking=false 必须显式发**。"""
        return {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.s.temperature,
            "max_tokens": int(max_tokens),
            "enable_thinking": bool(self.s.enable_thinking),
        }

    def _post(self, payload: Dict) -> Dict:
        url = self.base_url + self.api_path
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.api_key})
        with urllib.request.urlopen(req, timeout=self.s.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    @staticmethod
    def _error_code(body: str) -> str:
        m = re.search(r'"code"\s*:\s*"?([0-9]+)"?', body or "")
        return m.group(1) if m else ""

    def call_text(self, prompt: str, max_tokens: int = None,
                  tag: str = "call") -> Tuple[str, CallUsage]:
        """发一次调用，返回 (文本, 用量)。失败按类别退避重试。"""
        self._require()
        mt = int(max_tokens or self.s.max_tokens_plan)
        payload = self._payload(prompt, mt)
        last = None
        for attempt in range(self.s.max_retry):
            try:
                obj = self._post(payload)
                usage = self._usage_of(obj)
                txt = self._text_of(obj)
                self.calls.append({"tag": tag, "usage": usage.as_dict(),
                                   "prompt_chars": len(prompt),
                                   "attempt": attempt + 1,
                                   "prompt": prompt,
                                   "raw_text": txt})
                return txt, usage
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "ignore")
                except Exception:
                    pass
                code = self._error_code(body)
                last = "HTTP %s code=%s %s" % (exc.code, code, body[:160])
                if code in RPM_CODES:
                    wait = min(MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt))
                elif code in TPM_CODES:
                    wait = TPM_BACKOFF
                elif exc.code == 429:
                    wait = min(MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt))
                else:
                    raise CallError("调用失败：%s" % last)
                time.sleep(wait)
            except Exception as exc:
                last = "%s: %s" % (type(exc).__name__, exc)
                time.sleep(min(MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt)))
        raise CallError("重试 %d 次仍失败：%s" % (self.s.max_retry, last))

    @staticmethod
    def _usage_of(obj: Dict) -> CallUsage:
        u = (obj or {}).get("usage") or {}
        det = u.get("completion_tokens_details") or {}
        return CallUsage(
            prompt_tokens=int(u.get("prompt_tokens") or 0),
            completion_tokens=int(u.get("completion_tokens") or 0),
            reasoning_tokens=int(det.get("reasoning_tokens") or 0),
            total_tokens=int(u.get("total_tokens") or 0),
            raw=u)

    @staticmethod
    def _text_of(obj: Dict) -> str:
        try:
            return (obj["choices"][0]["message"]["content"] or "")
        except Exception:
            raise CallError("返回结构不含 choices[0].message.content")

    def call_json(self, prompt: str, max_tokens: int = None,
                  tag: str = "call") -> Tuple[Optional[Dict], CallUsage]:
        """发一次调用并解析 JSON。解析失败返回 (None, usage)，不抛异常——
        上层需要能区分「接口失败」(抛 CallError) 与「模型输出不是 JSON」。
        """
        txt, usage = self.call_text(prompt, max_tokens=max_tokens, tag=tag)
        return extract_json(txt), usage

    def drain_calls(self) -> list:
        """取走并清空本实例的调用记录（含完整 prompt 与原始输出）。

        逐题落盘用：调用方在每题结束后 drain，保证 calls.jsonl 与 rows 按 iid 对齐，
        且不会把上一题的调用算进下一题。**不改动任何调用行为。**
        """
        out = list(self.calls)
        self.calls.clear()
        return out

    def summary(self) -> Dict:
        return {"n_calls": len(self.calls),
                "prompt_tokens": sum(c["usage"]["prompt_tokens"] for c in self.calls),
                "completion_tokens": sum(c["usage"]["completion_tokens"] for c in self.calls),
                "reasoning_tokens": sum(c["usage"]["reasoning_tokens"] for c in self.calls)}


FENCE_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def extract_json(text: str) -> Optional[Dict]:
    """从模型输出里抠出 JSON 对象。三段依次尝试，全部失败返回 None。

    **不得用「找到第一个 { 到最后一个 }」这种粗暴截取**：
    模型常在 JSON 前后写说明文字，其中也含花括号。
    """
    if not text:
        return None
    for m in FENCE_JSON.finditer(text):
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    s = text.strip()
    if s.startswith("{"):
        try:
            return json.loads(s)
        except Exception:
            pass
    start = s.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(s)):
            if s[i] == "{":
                depth += 1
            elif s[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(s[start:i + 1])
                    except Exception:
                        break
        start = s.find("{", start + 1)
    return None
