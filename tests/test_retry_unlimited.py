#!/usr/bin/env python3
"""无限立即重试（max=-1 / wait_ms=0 / ignore_retry_after）测试。

覆盖：策略引擎不封顶、不采信上游 Retry-After、循环体零睡眠连打直到成功。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import gateway.gateway as gw
from gateway.policy import PolicyEngine

UNLIMITED = {
    "max": -1,
    "ignore_retry_after": True,
    "on": {
        cls: [{"kind": "retry", "wait_ms": 0}]
        for cls in ("rate_limit", "server", "timeout")
    },
}


def test_engine_unlimited_cap_keeps_retrying():
    eng = PolicyEngine({"retry": UNLIMITED, "model": "m", "id": "p"})
    for attempt in (0, 3, 1000, 10**6):
        acts = eng.actions_for("rate_limit", attempt=attempt)
        assert acts == [{"kind": "retry", "wait_ms": 0}], attempt


def test_engine_ignore_retry_after():
    eng = PolicyEngine({"retry": UNLIMITED, "model": "m", "id": "p"})
    acts = eng.actions_for("rate_limit", attempt=5, retry_after_s=30.0)
    assert acts == [{"kind": "retry", "wait_ms": 0}]  # 不取 30s，也不取 100ms 下限

    default_eng = PolicyEngine({"retry": {"max": 3}, "model": "m", "id": "p"})
    acts2 = default_eng.actions_for("rate_limit", attempt=0, retry_after_s=30.0)
    assert acts2[0]["wait_ms"] == 30000


def test_engine_server_and_timeout_also_unlimited():
    eng = PolicyEngine({"retry": UNLIMITED, "model": "m", "id": "p"})
    for cls in ("server", "timeout", "rate_limit"):
        assert eng.actions_for(cls, attempt=50) == [{"kind": "retry", "wait_ms": 0}], cls


# ---------------------------------------------------------------- 集成：连打直到成功


def _resp(status: int, body: str = "{}"):
    return httpx.Response(status, text=body, headers={"Retry-After": "7"})


class _Backend:
    name = "sensenova-test"
    online = True
    static = False
    proxy = None
    active = 0
    last_used = 0.0
    rps_cooldown_until = 0.0
    rps_last = 0.0

    def __init__(self):
        self.cfg = {"backend": "online", "base_url": "http://fake", "retry": UNLIMITED}

    def base(self):
        return "http://fake/v1"

    def headers(self):
        return {}

    @property
    def _api_key(self):
        return None


def test_immediate_retry_burns_through_429_and_500(monkeypatch):
    """429×3 + 500×2 后 200：全程零睡眠、无 503 透传。"""
    script = [_resp(429), _resp(429), _resp(503), _resp(500), _resp(200, '{"ok":1}')]
    calls = {"n": 0}
    sleeps: list[float] = []

    async def fake_post(backend, path, p, absolute=False):
        calls["n"] += 1
        return script.pop(0)

    async def fake_route(raw, ctx_hint=0, sid=None, exclude=None, **kw):
        return "sensenova-test", raw or "m", sid

    class _Asyncio:
        def __getattr__(self, k):
            return getattr(asyncio, k)

        async def sleep(self, s):
            sleeps.append(s)
            await asyncio.sleep(0)

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "ensure", lambda name, *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(gw, "BACKENDS", {"sensenova-test": _Backend()})
    monkeypatch.setattr(gw, "asyncio", _Asyncio())
    monkeypatch.setattr(gw, "NOTIFY_STORE", type("S", (), {"emit": staticmethod(lambda *a, **k: None)})())
    monkeypatch.setattr(gw, "METRICS", [])

    out = asyncio.run(
        gw._post_json_with_retry("/chat/completions", {"model": "m", "messages": []}, None, "m", 0)
    )
    assert out.status_code == 200, out.text
    assert calls["n"] == 5
    assert set(sleeps) <= {0.0}, sleeps  # 全部零等待


# ---------------------------------------------------------------- 对冲（并行延时）重试


def test_hedge_cfg_parsing():
    assert gw._hedge_cfg({"retry": {"hedge": {"n": 3, "delay_ms": 250}}}) == (3, 0.25)
    assert gw._hedge_cfg({"retry": {"hedge": {"n": 1}}}) == (0, 0.0)
    assert gw._hedge_cfg({}) == (0, 0.0)
    assert gw._hedge_cfg({"retry": {"hedge": {"n": "x"}}}) == (0, 0.0)


def test_hedge_open_stream_first_success_wins(monkeypatch):
    class FC:
        def __init__(self):
            self.closed = False

        async def aclose(self):
            self.closed = True

    class FR:
        def __init__(self, status):
            self.status_code = status
            self.closed = False

        async def aclose(self):
            self.closed = True

    opened = {"n": 0, "closed": 0}

    async def fake_open(backend, path, p):
        opened["n"] += 1
        idx = opened["n"]
        await asyncio.sleep(0.005 * idx)
        return FC(), FR(429 if idx <= 2 else 200)

    monkeypatch.setattr(gw, "_upstream_open_stream", fake_open)
    client, resp, launched = asyncio.run(
        gw._hedge_open_stream(_Backend(), "/chat", {"model": "m"}, 3, 0.01)
    )
    assert resp is not None and resp.status_code == 200
    assert client is not None and launched >= 3
