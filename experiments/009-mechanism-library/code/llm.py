"""LLM 调用封装：单一模型、强制关推理、429 指数退避。

配置来源
--------
`.env`（已 gitignore，不入库、不回显）。本模块**只读**该文件，不写、不打印凭据。
项目只设一个生成式模型角色，不做多模型探测——换模型必须由用户明确裁定。

关键事实（2026-11-08 实测，见设计文档 §17.17.11）
----------------------------------------------
1. `Qwen/Qwen3-8B` 默认开启推理；**`enable_thinking=false` 是唯一有效的关闭方式**。
   `reasoning_effort=low` 在本服务完全无效。
2. 免费额度 RPM 很低：连续无缓存的调用，第 3 次即返回 429
   `{"code":50601,...,"RPM limit reached."}`。
3. 正确应对是**指数退避**，不是固定 15 秒间隔——间隔是猜的，退避按实际拒绝响应走。
   （早期版本设过固定 15s 间隔，那是错的。）
4. embedding / reranker 走独立配额，不计入生成式 RPM。

设计约束
--------
- 每次调用必须记 `prompt_tokens` / `completion_tokens` / `reasoning_tokens`，
  供成本账本消费。不记就等于把开销藏起来。
- `temperature=0`，`enable_thinking=False`，请求参数全部落进返回的 `usage`。
- 失败重试有上限（默认 5 次），超过即抛出，**不允许静默返回空**——
  否则「机制无效」与「接口失败」会混为一谈。

用法
----
    from llm import call_json, call_text
    obj, usage = call_json("只输出 JSON: {...}", max_tokens=300)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV = ROOT / ".env"

DEFAULT_MAX_RETRY = 5
BASE_BACKOFF = 2.0
MAX_BACKOFF = 60.0

# ---------------------------------------------------------------- TPM 退避
# 2026-11-10 实测（Lead 逐项探测，已授权本轮修改）：
#   限流分两类，恢复时间差一个量级，**必须分开退避**：
#     50601 / RPM  每秒请求数超限，恢复快（秒级）-> 保留 2s 基数
#     50602 / TPM  每分钟 token 数超限，必须等滑动窗口滚过去（60s 级）
# 实测：背靠背连发 12 次 3400 token 请求，成功 1 次、失败 11 次；
#       滚动 60s 窗口内成功 token 峰值 3407；小请求能跑到 5797 token/min。
#       即额度量级 3-6k token/min，**一次 call1 就能吃满一分钟**。
# 原配置（基数 2s、重试 5 次、总退避 30s）短于 60s 窗口，必然重试失败。
TPM_MAX_RETRY = 6
TPM_BASE_BACKOFF = 20.0
TPM_MAX_BACKOFF = 120.0
"""TPM 退避：20+40+80+120+120 ≈ 380s 上限，覆盖 60s 窗口且不无限等待。

为什么不是「一律加长」：RPM 类限流秒级就恢复，用 20s 基数纯属浪费额度。
两类分开，各按各自的恢复时间退避。
"""


def _load_env(path: Path = ENV):
    """读 .env（KEY=VALUE 每行）。不打印任何值。"""
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


_ENV = _load_env()
BASE_URL = _ENV.get("LLM_BASE_URL", "").rstrip("/")
MODEL = _ENV.get("LLM_MODEL", "")
API_PATH = _ENV.get("LLM_API_PATH", "/chat/completions")
API_KEY = _ENV.get("LLM_API_KEY") or _ENV.get("OPENAI_API_KEY") or ""


def available() -> bool:
    return bool(BASE_URL and MODEL and API_KEY)


def _post(payload, timeout=120):
    url = BASE_URL + API_PATH
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {API_KEY}"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


REPAIR_NONE = ""


def _try_parse(s):
    try:
        return json.loads(s)
    except Exception:
        return None


_EVIDENCE_PAT = re.compile(
    r'("evidence"\s*:\s*")(.*?)("\s*(?:\}|,\s*"(?:f|c|cid|verdict|evidence)"))', re.S)


def _fix_evidence_quotes(t):
    """把 evidence 值内部未转义的双引号补上转义。返 (新文本, 原文列表, 修复后列表)。

    Lead 2026-11-10 规定：这条修复**必须**逐字校验「修复后 evidence == 原文」，
    校验不过就不许用。故这里把原文与修复后内容一并返回，由调用方核验，
    核验失败时 _repair_json 拒绝采纳该修复。
    """
    originals, fixed = [], []
    pat = _EVIDENCE_PAT

    def repl(m):
        head, body, tail = m.group(1), m.group(2), m.group(3)
        originals.append(body)
        ph = "\x00DSHQ\x00"
        b = body.replace('\\"', ph)     # 保护已正确转义的
        b = b.replace('"', '\\"')       # 其余补转义
        b = b.replace(ph, '\\"')        # 还原成标准转义形式
        fixed.append(b)
        return head + b + tail

    return pat.sub(repl, t), originals, fixed


def _evidence_content_ok(obj, originals, fixed):
    """校验 unescaped_quotes 修复没有改变 evidence 内容。

    做法：把解析出的 evidence 重新做「去转义」比对——
    修复后字符串按 JSON 语义还原，应等于原文（原文里那些引号就是真实内容）。
    """
    if not originals or not fixed:
        return True
    got = []
    for j in (obj.get("judgments") or []) if isinstance(obj, dict) else []:
        if isinstance(j, dict):
            got.append(str(j.get("evidence") or ""))
    if len(got) != len(originals):
        return False
    # 原文中未转义的引号在解析后就是普通引号，二者应逐字相同
    for g, o in zip(got, originals):
        if g != o:
            return False
    return True


def _repair_json(s):
    """返回 (obj, repair_kinds)。空 list 表示未修复。**只做语法层修复。**

    允许（2026-11-10 Lead 批准，严格限定）：
      fence       去 ```json 围栏与前后废话（原有行为）
      comma_quote 对象之间多一个孤立引号   ,"{  ->  ,{
      trailing_comma 尾逗号                ,}  ->  }
      toplevel_array 顶层被数组包裹        [{"judgments":...}] -> {...}
    禁止：补全缺失 judgment、猜测 verdict、修补 evidence 内容、
          任何改变 verdict/evidence 语义的改动。
    """
    kinds = []
    t = s
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m and m.group(1).strip() != t.strip():
        t = m.group(1).strip()
        kinds.append("fence")

    obj = _try_parse(t)
    if obj is not None:
        # 顶层是合法 JSON 数组、元素为 dict -> 归一化成第一个 dict（R2）
        # **必须先做这一步**：否则 [_try_parse] 会直接返回 list，
        # 上层拿到 list 后 .get("judgments") 会 AttributeError。
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            return obj[0], kinds + ["toplevel_array"]
        return obj, kinds

    t2 = re.sub(r',\s*"\s*\{', ",{", t)
    if t2 != t:
        obj = _try_parse(t2)
        if obj is not None:
            return obj, kinds + ["comma_quote"]
        t = t2

    t3 = re.sub(r",\s*([\]}])", r"\1", t)
    if t3 != t:
        obj = _try_parse(t3)
        if obj is not None:
            return obj, kinds + ["trailing_comma"]
        t = t3

    # R2：顶层被数组包裹 —— 先按 JSON 解析整个数组，若得到 [dict] 就取第一个 dict
    if t.lstrip().startswith("["):
        lst = _try_parse(t)
        if isinstance(lst, list) and lst and isinstance(lst[0], dict):
            return lst[0], kinds + ["toplevel_array"]

    # R5：evidence 内含**未转义的双引号**（模型直接粘 Python 代码，如
    #     "evidence":"join(["<a>", "<img>"], ...)"）。
    #     这是 2026-11-10 40 题里 5 题整体判 0 条的唯一原因（out_tok 只 871-1333，
    #     不是截断、不是模型没答）。
    #     做法：把 evidence 字符串**内部**的引号补上转义。内容本身逐字不变，
    #     只改语法层。**注意：这在 Lead 最初的白名单之外**（白名单禁止"修补
    #     evidence 字符串内容"），已单独上报，标记为 unescaped_quotes。
    t_esc, _orig, _fixed = _fix_evidence_quotes(t)
    if t_esc != t:
        obj = _try_parse(t_esc)
        if obj is not None:
            # **硬性校验**（Lead 要求）：修复后的 evidence 内容必须与原文逐字一致。
            # 只补了语法转义，内容一个字符都不许变；不一致则拒绝采纳这条修复。
            if _evidence_content_ok(obj, _orig, _fixed):
                return obj, kinds + ["unescaped_quotes"]
        t = t_esc

    # 【substring 兜底已禁用】2026-11-10 Lead 裁定：
    # 取第一个 { 到最后一个 } 会在**任何**解析失败时兜底，
    # 无法区分「前面有废话」和「JSON 本身坏了」，可能把结构性错误悄悄掩盖，
    # 且一旦生效就无法审计。故不启用：需要它时直接 FAILED，
    # 上层据此把该题判 fail:incomplete，不进分母。
    # 仍做检测以便告警（字段名带 _DISABLED），但不返回解析结果。
    i, j = t.find("{"), t.rfind("}")
    if i > 0 and j > i:
        obj = _try_parse(t[i:j + 1])
        if obj is not None:
            return None, kinds + ["substring_DISABLED"]

    return None, kinds + ["FAILED"]


def _extract_json(s):
    """从自由文本里取出第一个 JSON 对象（旧接口，返回 obj 或 None）。"""
    return _extract_json_ex(s)[0]


def _extract_json_ex(s):
    """返回 (obj, repair_kinds)。repair_kinds 为 [] 表示**未做任何修复**。"""
    if not s:
        return None, []
    return _repair_json(s.strip())


def call_text(prompt, max_tokens=400, temperature=0.0,
              max_retry=DEFAULT_MAX_RETRY, verbose=False):
    """调一次生成式模型，返回 (文本, usage)。

    429 用**指数退避**重试；其他错误不重试，直接抛。
    """
    if not available():
        raise RuntimeError(
            "LLM 未配置：.env 需含 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY")

    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "enable_thinking": False,      # 唯一有效的关推理开关
    }

    last_err = None
    for attempt in range(max_retry):
        try:
            resp = _post(payload)
            ch = (resp.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            text = msg.get("content") or ""
            u = resp.get("usage") or {}
            usage = {
                "prompt_tokens": u.get("prompt_tokens", 0),
                "completion_tokens": u.get("completion_tokens", 0),
                "reasoning_tokens": (u.get("completion_tokens_details") or {}
                                     ).get("reasoning_tokens", 0),
                "model": MODEL,
                "attempts": attempt + 1,
            }
            if not text.strip():
                # 空响应不重试：模型确实没输出，重试也是空
                raise RuntimeError(f"模型返回空内容: {json.dumps(resp)[:300]}")
            return text, usage

        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")
            except Exception:
                pass
            last_err = f"HTTP {e.code}: {body[:200]}"
            # 两类限流分开识别（2026-11-10 实测，见文件头 TPM 退避注释）
            is_tpm = ("50602" in body or "TPM" in body)
            is_rpm = (not is_tpm) and (
                e.code == 429 or "50601" in body
                or "RPM" in body or "rate" in body.lower())
            if is_tpm:
                # TPM 必须等滑动窗口滚过去，基数 20s；重试上限单列
                limit = max(max_retry, TPM_MAX_RETRY)
                if attempt < limit - 1:
                    wait = min(TPM_MAX_BACKOFF,
                               TPM_BASE_BACKOFF * (2 ** attempt))
                    if verbose:
                        print(f"    [TPM 退避 {wait:.0f}s] {last_err[:80]}",
                              file=sys.stderr, flush=True)
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"LLM 调用失败（TPM 退避耗尽）: {last_err}")
            if is_rpm and attempt < max_retry - 1:
                wait = min(MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt))
                if verbose:
                    print(f"    [RPM 退避 {wait:.0f}s] {last_err[:80]}",
                          file=sys.stderr, flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"LLM 调用失败: {last_err}")

        except urllib.error.URLError as e:
            last_err = f"URLError: {e}"
            if attempt < max_retry - 1:
                wait = min(MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt))
                if verbose:
                    print(f"    [网络退避 {wait:.0f}s] {last_err[:80]}",
                          file=sys.stderr, flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"LLM 调用失败: {last_err}")

    raise RuntimeError(f"LLM 调用失败（重试耗尽）: {last_err}")


def call_json(prompt, max_tokens=400, temperature=0.0,
              max_retry=DEFAULT_MAX_RETRY, verbose=False):
    """调模型并解析 JSON。解析失败返回 (None, usage)——**不抛异常**。

    返回 None 是有意义的信号：机制可以据此退回基线行为，但必须把
    「规划失败」计入统计，不能静默当作「机制无效」。
    """
    text, usage = call_text(prompt, max_tokens=max_tokens,
                            temperature=temperature,
                            max_retry=max_retry, verbose=verbose)
    obj = _extract_json(text)
    usage = dict(usage)
    usage["parsed"] = obj is not None
    return obj, usage