"""Bind the frozen SWE-Adept localizer to our snapshots and SiliconFlow."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path, PureWindowsPath
import sys
import time
from types import ModuleType
from urllib.parse import urlsplit

import tiktoken

from src.config.paths import PATHS
from src.faithful.bridge import RateLimitExhausted, _request_chatgpt_engine, load_env


MODEL = "Qwen/Qwen3-8B"
REVISION = "281f466d74a333ed783baf924da13369c720d110"
UPSTREAM = PATHS.root / "baselines" / "swe-adept" / "upstream" / REVISION / "code_location"
FILTERS = 2
MAX_OUTPUT = 896
MAX_SEARCH_OUTPUT = 384
MAX_INPUT = 6750
PACE_WINDOW = 65.0


def retry_delay(retry_after, fallback):
    if not retry_after:
        return fallback
    try:
        seconds = float(retry_after)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(retry_after)
        except ValueError:
            return fallback
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
    return max(fallback, seconds) if math.isfinite(seconds) else fallback


def relative_path(raw):
    path = PureWindowsPath(raw)
    if path.drive or path.root or any(part == ".." or ":" in part for part in path.parts):
        return None
    return path.as_posix()


def export_snapshot(connection, snapshot_id, repo, commit, directory):
    snapshot = connection.execute(
        "SELECT repo, base_commit FROM snapshots WHERE snapshot_id=?", (snapshot_id,)
    ).fetchone()
    if snapshot != (repo, commit):
        raise ValueError(f"Snapshot mismatch for {snapshot_id}")
    directory.mkdir()
    paths = set()
    for path, payload in connection.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f USING(file_version_id) "
        "WHERE m.snapshot_id=? AND f.status='materialized_searchable' ORDER BY m.path",
        (snapshot_id,),
    ):
        content = json.loads(payload).get("content")
        if not isinstance(content, str) or relative_path(path) != path or path == ".":
            continue
        target = directory / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        paths.add(path)
    if not paths:
        raise ValueError(f"No searchable files in {snapshot_id}")
    return paths


def project_locations(connection, snapshot_id, paths, locations):
    """Resolve explicit function predictions using the snapshot's symbol metadata."""
    files, functions = {}, {}
    rejected = 0
    for loc in locations:
        path = relative_path(loc.get("File path", ""))
        if path not in paths:
            rejected += 1
            continue
        files[path] = None
        name = loc.get("Function name")
        if not name:
            continue
        name = name.strip().removesuffix("()").replace("::", ".")
        owner = loc.get("Class name")
        if owner and not name.startswith(f"{owner}."):
            name = f"{owner}.{name}"
        candidates = []
        for (payload,) in connection.execute(
            "SELECT e.payload_json FROM snapshot_file_memberships m "
            "JOIN evidence_units e USING(file_version_id) "
            "WHERE m.snapshot_id=? AND m.path=? AND e.unit_type IN ('function','method')",
            (snapshot_id, path),
        ):
            unit = json.loads(payload)
            qname = unit["qualified_name"]
            if qname == name or qname.endswith(f".{name}"):
                candidates.append(unit)
        start = loc.get("Start line")
        if len(candidates) > 1 and isinstance(start, int):
            candidates = [u for u in candidates if u["start_line"] <= start <= u["end_line"]]
        names = {u["qualified_name"] for u in candidates}
        if len(names) == 1:
            functions[(path, names.pop())] = None
        else:
            rejected += 1
    return list(files), list(functions), rejected


class RequestBudgetExceeded(RuntimeError):
    pass


class ContextBudgetExceeded(ValueError):
    pass


class SiliconFlow:
    def __init__(self, interval, tokens_per_window):
        env = load_env()
        self.base_url = env["LLM_BASE_URL"].rstrip("/")
        endpoint = urlsplit(self.base_url)
        if (endpoint.scheme, endpoint.hostname, env.get("LLM_MODEL")) != (
            "https", "api.siliconflow.cn", MODEL
        ) or not env.get("LLM_API_KEY"):
            raise ValueError("Expected the SiliconFlow China endpoint and Qwen/Qwen3-8B")
        os.environ["OPENAI_API_KEY"] = env["LLM_API_KEY"]
        self.interval = interval
        self.next_request = 0.0
        self.tokens_per_window = tokens_per_window
        self.recent = deque()
        self.estimation_ratio = 1.15
        self.encoding = tiktoken.get_encoding("o200k_base")

    def begin(self, budget, ledger, record_call):
        self.budget = budget
        self.accepted = 0
        self.ledger = ledger
        self.record_call = record_call

    def pace(self, estimated_tokens):
        while True:
            now = time.monotonic()
            while self.recent and self.recent[0][0] <= now - PACE_WINDOW:
                self.recent.popleft()
            delay = self.next_request - now
            if self.recent and sum(tokens for _, tokens in self.recent) + estimated_tokens > self.tokens_per_window:
                delay = max(delay, self.recent[0][0] + PACE_WINDOW - now)
            if delay <= 0:
                self.next_request = now + self.interval
                return
            time.sleep(delay)

    def completion(self, *, model, messages, tools, temperature, tool_choice=None):
        if model != MODEL:
            raise ValueError("Unexpected generation model")
        phase = "search" if tool_choice == "auto" else "filter"
        if self.accepted >= self.budget:
            raise RequestBudgetExceeded
        messages = [self.clean_message(message) for message in messages]
        if phase == "filter":
            # The upstream filtering prompts ask for final text rather than another tool call.
            tools = []
        messages, clipped = self.bound_context(messages, tools)
        max_output = MAX_SEARCH_OUTPUT if phase == "search" else MAX_OUTPUT
        payload = {"model": model, "messages": messages, "temperature": temperature,
                   "max_tokens": max_output}
        if tools:
            payload.update(tools=tools, tool_choice="auto")
        estimate = len(self.encoding.encode_ordinary(json.dumps(payload, ensure_ascii=False))) + 128
        reserved = round(estimate * self.estimation_ratio) + max_output
        fallback = PACE_WINDOW
        while True:
            try:
                response = self.send(payload, phase, clipped, estimate, reserved, fallback)
            except RateLimitExhausted:
                # HTTP 429 confirms that this decision was rejected before generation.
                fallback = min(300, fallback * 2)
            else:
                self.accepted += 1
                return response

    def send(self, payload, phase, clipped, estimate, reserved, fallback):
        wait_started = time.monotonic()
        self.pace(reserved)
        wait_s = round(time.monotonic() - wait_started, 3)
        sent_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        calls = []
        try:
            response = _request_chatgpt_engine(
                payload, None, base_url=self.base_url, max_retries=1,
                ledger=calls, enable_thinking=False,
            )
            choice = response.choices[0]
            calls[-1].update(finish_reason=choice.finish_reason,
                             tools=[call.function.name for call in choice.message.tool_calls or []])
            return response
        except RateLimitExhausted as exc:
            headers = exc.__cause__.response.headers
            retry_after = headers.get("Retry-After")
            scope = calls[-1]["limit_scope"]
            delay = retry_delay(retry_after, fallback if scope not in ("TPD", "RPD") else 900.0)
            calls[-1].update(retry_after=retry_after, backoff_s=delay,
                             request_id=headers.get("x-request-id") or headers.get("x-trace-id"))
            self.next_request = max(self.next_request, time.monotonic() + delay)
            print(f"  HTTP 429 {scope or 'unspecified'} {phase} decision={self.accepted + 1} "
                  f"retry_in_s={delay:.0f}", flush=True)
            raise
        finally:
            for call in calls:
                if call["status"] == "ok":
                    prompt = call["prompt_tokens"]
                    self.recent.append((time.monotonic(), (prompt + call["completion_tokens"]) or reserved))
                    self.estimation_ratio = max(self.estimation_ratio, 1.05 * prompt / estimate)
                elif call.get("limit_scope") == "TPM":
                    self.tokens_per_window = max(8000, round(0.8 * self.tokens_per_window))
                event = {**call, "phase": phase, "decision": self.accepted + 1,
                         "sent_at_utc": sent_at, "context_clipped": clipped, "pacing_s": wait_s,
                         "estimated_prompt_tokens": estimate, "tokens_per_window": self.tokens_per_window}
                self.ledger.append(event)
                self.record_call(event)

    @staticmethod
    def clean_message(message):
        allowed = {"role", "content", "tool_call_id", "tool_calls"}
        return {key: value for key, value in message.items() if key in allowed and value is not None}

    def bound_context(self, messages, tools):
        """Limit source observations first, preserving tool call/response pairing."""
        encode = self.encoding.encode_ordinary
        sizes = [len(encode(json.dumps(message, ensure_ascii=False))) for message in messages]
        overhead = len(encode(json.dumps(tools, ensure_ascii=False))) + 128
        excess = sum(sizes) + overhead - MAX_INPUT
        clipped = 0
        candidates = sorted(
            (i for i, message in enumerate(messages) if message["role"] == "tool"),
            key=lambda i: -sizes[i],
        )
        # The last filter message embeds source excerpts and an instruction at the end.
        if messages[-1]["role"] == "user" and "Here is the actual code content" in messages[-1].get("content", ""):
            candidates.append(len(messages) - 1)
        # The original issue can itself contain a large traceback or reproducer.
        if len(messages) > 1 and messages[1]["role"] == "user" and 1 not in candidates:
            candidates.append(1)
        for i in candidates:
            if excess <= 0:
                break
            tokens = encode(messages[i].get("content", ""))
            trim = min(excess + 32, max(0, len(tokens) - 256))
            if trim:
                keep = (len(tokens) - trim) // 2
                messages[i]["content"] = (
                    self.encoding.decode(tokens[:keep]) + "\n[Source excerpt clipped]\n"
                    + self.encoding.decode(tokens[-keep:])
                )
                excess -= sizes[i] - len(encode(json.dumps(messages[i], ensure_ascii=False)))
                clipped += 1
        if excess > 0:
            raise ContextBudgetExceeded("Prompt exceeds the input budget after clipping source excerpts")
        return messages, clipped


def load_upstream(transport):
    # Substitute only the two LiteLLM transport symbols used by the frozen code.
    module = ModuleType("litellm")
    if transport is not None:
        module.completion = transport.completion
    module.completion_cost = lambda **kwargs: 0.0
    sys.modules["litellm"] = module
    sys.path.insert(0, str(UPSTREAM))
    import code_location_agent as author
    from build_code_tree.chunking import code_tree
    return author, code_tree


def bind_snapshot_tools(author, paths):
    """Constrain author disk lookups to the exported files and bridge Windows paths."""
    import code_location_utils as utils
    from tools.find_file import find_file

    def scoped_find(file_name, dir_path="."):
        name = relative_path(file_name)
        directory = relative_path(dir_path.lstrip("/"))
        if name is None or directory is None:
            return "No matches inside the repository for this path"
        return find_file(name, directory)

    def scoped_format(text, chunks_file):
        result = []
        for entry in utils.parse_code_locations(text):
            path = relative_path(entry.get("File path", ""))
            if path not in paths:
                continue
            entry["File path"] = str(Path(path))
            result.append("\n".join(f"{key}: {value}" for key, value in entry.items()))
        safe_text = "<code_location>\n" + "\n\n".join(result) + "\n</code_location>"
        return utils.format_code_content(safe_text, chunks_file)

    author.find_file = scoped_find
    author.format_code_content = scoped_format


def release_snapshot_tools():
    from tools import find_child_function, find_code_content, find_code_definition, find_file

    find_child_function.FUNCTION_CLASS_CHUNKS = []
    find_code_content.CODE_CHUNKS = []
    find_code_definition.FUNCTION_CLASS_CHUNKS = []
    find_file.REPO_PATH = None
