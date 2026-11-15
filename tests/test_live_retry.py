"""模型请求重试回归测试。模拟 SDK 传输，不调用服务端。"""

import json

import pytest

from src.faithful import bridge


@pytest.fixture
def request_transport(monkeypatch):
    openai = pytest.importorskip("openai")
    httpx = pytest.importorskip("httpx")
    original_client = openai.OpenAI

    def setup(*statuses):
        pending = iter(statuses)
        requests, sleeps, ledger = [], [], []

        def respond(request):
            requests.append(request)
            status = next(pending)
            if status == "timeout":
                raise httpx.ReadTimeout("reply not received", request=request)
            if status == 429:
                return httpx.Response(status, json={"error": {"message": "rate limit"}})
            return httpx.Response(200, json={
                "id": "test", "object": "chat.completion", "created": 0,
                "model": "test", "choices": [],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            })

        def client(**kwargs):
            return original_client(
                api_key="test",
                http_client=httpx.Client(transport=httpx.MockTransport(respond)),
                **kwargs,
            )

        monkeypatch.setattr(openai, "OpenAI", client)
        monkeypatch.setattr(bridge.time, "sleep", sleeps.append)

        def send(max_attempts=6):
            return bridge._request_chatgpt_engine(
                {"model": "test", "messages": [{"role": "user", "content": "test"}]},
                None, base_url="https://test.invalid", max_retries=max_attempts, ledger=ledger,
            )

        return send, requests, sleeps, ledger

    return setup


def test_read_timeout_stops_before_reissuing_request(request_transport):
    send, requests, sleeps, ledger = request_transport("timeout", 429)
    with pytest.raises(bridge.RequestOutcomeUnknown, match="APITimeoutError"):
        send()
    assert len(requests) == 1
    assert sleeps == []
    assert ledger[0]["status"] == "APITimeoutError"


def test_rate_limit_retries_stop_waiting_after_last_attempt(request_transport):
    send, requests, sleeps, ledger = request_transport(429, 429, 429)
    with pytest.raises(RuntimeError, match="429"):
        send(max_attempts=3)
    assert len(requests) == 3
    assert sleeps == [10, 20]
    assert [call["backoff_s"] for call in ledger] == [10, 20, 0]


def test_successful_retry_keeps_usage(request_transport):
    send, requests, sleeps, ledger = request_transport(429, 200)
    assert send().id == "test"
    assert len(requests) == 2
    assert json.loads(requests[0].content) == json.loads(requests[1].content)
    assert sleeps == [10]
    assert [call["status"] for call in ledger] == ["rate_limited", "ok"]
    assert ledger[-1]["prompt_tokens"] == 3
    assert ledger[-1]["completion_tokens"] == 2
