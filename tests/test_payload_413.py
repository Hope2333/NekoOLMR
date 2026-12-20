#!/usr/bin/env python3
"""413 载荷过大：网关内部压缩 + 立即重试，不向下游暴露 413。

覆盖：
- _shrink_payload 单元（max_tokens 封顶 / system 保留 / 尾部保留 / 最后 user 保留）
- 非流式：413 → 压缩重试 → 200（客户端只见成功；重试计数 +2）
- 非流式：始终 413 → 网关自撰 503（payload_too_large），绝不透传 413
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import gateway.gateway as gw
from gateway.notify import NotifyStore


@pytest.fixture(autouse=True)
def _isolate_notifications(tmp_path, monkeypatch):
    """Round11 P1-1：413 耗尽测试会走 _emit_elastic，隔离掉真实 NOTIFY_STORE 防污染用户通知文件。"""
    monkeypatch.setattr(gw, "NOTIFY_STORE", NotifyStore(path=str(tmp_path / "notifications.jsonl")))


class _FakeBackend:
    name = "fake-413"
    online = True
    static = False
    proxy = None
    active = 0
    last_used = 0.0
    rps_cooldown_until = 0.0
    rps_last = 0.0

    def __init__(self):
        self.cfg = {"backend": "online", "base_url": "http://fake", "max_chain": 1}

    def base(self):
        return "http://fake/v1"

    def headers(self):
        return {}

    @property
    def _api_key(self):
        return None


def _messages(n: int, size: int = 400) -> list[dict]:
    out = [{"role": "system", "content": "sys"}]
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        out.append({"role": role, "content": ("x" * size) + str(i)})
    return out


def test_shrink_payload_caps_and_keeps_tail():
    p = {
        "max_tokens": 8192,
        "messages": _messages(10),
        "model": "m",
    }
    s1 = gw._shrink_payload(p, 1)
    assert s1["max_tokens"] == 1024
    assert s1["messages"][0]["role"] == "system"
    assert s1["messages"][-1]["role"] == "user"
    assert len(s1["messages"]) < len(p["messages"])
    s2 = gw._shrink_payload(p, 2)
    assert s2["max_tokens"] == 512
    assert len(s2["messages"]) <= len(s1["messages"])
    # 原 payload 不被就地修改
    assert p["max_tokens"] == 8192 and len(p["messages"]) == 11


def test_413_shrinks_and_succeeds(monkeypatch):
    backend = _FakeBackend()
    calls: list[dict] = []
    state = {"n": 0}

    async def fake_route(model, ctx_hint, sid, exclude=None, vision=False):
        return backend.name, "upstream-model", ""

    async def fake_ensure(name, vision=False):
        return backend

    async def fake_post(b, path, payload, absolute=False):
        calls.append(json.loads(json.dumps(payload)))
        state["n"] += 1
        if state["n"] <= 2:
            return httpx.Response(413, text='{"error":"payload too large"}')
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    monkeypatch.setattr(gw, "BACKENDS", {backend.name: backend})
    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "ensure", fake_ensure)
    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw, "FAILOVER_ENABLED", False)
    monkeypatch.setattr(gw, "METRICS", [])
    before = int(gw.RETRY_STATS.get("payload_413", 0))

    payload = {"model": "m", "max_tokens": 8000, "messages": _messages(12)}
    resp = asyncio.run(gw._post_json_with_retry("/v1/chat/completions", payload, None, "fake-413", 0,
                                                _degeneracy_guard=False))
    assert resp.status_code == 200, resp.text
    assert state["n"] == 3
    assert len(calls[1]["messages"]) < len(calls[0]["messages"])
    assert calls[1]["max_tokens"] == 1024
    assert calls[2]["max_tokens"] == 512
    assert int(gw.RETRY_STATS.get("payload_413", 0)) - before == 2


def test_413_exhausted_authors_503(monkeypatch):
    backend = _FakeBackend()
    state = {"n": 0}

    async def fake_route(model, ctx_hint, sid, exclude=None, vision=False):
        return backend.name, "upstream-model", ""

    async def fake_ensure(name, vision=False):
        return backend

    async def fake_post(b, path, payload, absolute=False):
        state["n"] += 1
        return httpx.Response(413, text='{"error":"payload too large"}')

    monkeypatch.setattr(gw, "BACKENDS", {backend.name: backend})
    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "ensure", fake_ensure)
    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw, "FAILOVER_ENABLED", False)
    monkeypatch.setattr(gw, "METRICS", [])

    resp = asyncio.run(gw._post_json_with_retry("/v1/chat/completions",
                                                {"model": "m", "messages": _messages(6)},
                                                None, "fake-413", 0, _degeneracy_guard=False))
    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["error"]["type"] == "neko.upstream_error"
    assert body["error"]["neko"]["class"] == "payload_too_large"
    # 初始 + 2 级压缩
    assert state["n"] == 3
