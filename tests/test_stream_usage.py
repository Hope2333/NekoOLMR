"""流式收尾补记 usage（缓存命中/令牌统计）。"""
from __future__ import annotations

import asyncio
import time

import pytest

import gateway.gateway as gw


class FakeUpstream:
    def __init__(self, lines):
        self._lines = lines
        self.closed = False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aclose(self):
        self.closed = True


class FakeClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


@pytest.fixture()
def clean(monkeypatch):
    monkeypatch.setattr(gw, "METRICS", [])
    monkeypatch.setattr(gw, "_metrics_flush", lambda *a, **k: None)
    monkeypatch.setattr(gw, "BACKENDS", {})
    return None


def _drain(agen):
    async def run():
        out = []
        async for chunk in agen:
            out.append(chunk)
        return out

    return asyncio.run(run())


def test_stream_usage_recorded(clean):
    resp = FakeUpstream(
        [
            'data: {"choices":[{"delta":{"content":"hi"}}]}',
            'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":7,"prompt_tokens_details":{"cached_tokens":40}}}',
            "data: [DONE]",
        ]
    )
    resp._neko = {"backend": "b1", "upstream": "u1", "t0": time.monotonic()}
    client = FakeClient()
    chunks = _drain(gw._relay_sse(resp, client))
    assert any(b"[DONE]" in c for c in chunks)
    assert resp.closed and client.closed
    entry = gw.METRICS[-1]
    assert entry["backend"] == "b1" and entry["status"] == 200
    assert entry["tokens_prompt"] == 100
    assert entry["tokens_cached"] == 40
    assert entry["tokens_out"] == 7


def test_stream_without_usage_still_recorded(clean):
    resp = FakeUpstream(['data: {"choices":[{"delta":{"content":"x"}}]}', "data: [DONE]"])
    resp._neko = {"backend": "b2", "upstream": "u2", "t0": time.monotonic()}
    _drain(gw._relay_sse(resp, FakeClient()))
    entry = gw.METRICS[-1]
    assert entry["backend"] == "b2" and entry["status"] == 200
    assert entry["tokens_prompt"] == 0


def test_relay_without_tap_does_not_record(clean):
    resp = FakeUpstream(['data: {"choices":[]}', "data: [DONE]"])
    _drain(gw._relay_sse(resp, FakeClient()))
    assert gw.METRICS == []
