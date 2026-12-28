"""第十三轮审计 P2-1/P2-2 回归：notify since 时区 + 租约泄漏。"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import limits as lm
from gateway.notify import NotifyStore


# ---------------------------------------------------------------- P2-1 notify


def test_notify_list_naive_and_z_since(tmp_path):
    s = NotifyStore(str(tmp_path / "notifications.jsonl"))
    s.emit("e", "warn", "p", "m", "hello")
    # naive cutoff（视为 UTC）不再与 aware ts 比较时 TypeError
    assert len(s.list(since="2020-01-01T00:00:00")) == 1
    assert s.list(since="2999-01-01T00:00:00") == []
    # 带 Z / +00:00 同义
    assert len(s.list(since="2020-01-01T00:00:00Z")) == 1
    assert len(s.list(since="2020-01-01T00:00:00+00:00")) == 1
    # 非法 since：store 层保持「不过滤」
    assert len(s.list(since="not-a-date")) == 1


def test_notify_list_legacy_naive_ts(tmp_path):
    p = tmp_path / "notifications.jsonl"
    p.write_text(
        json.dumps({"id": "legacy", "ts": "2024-06-01T00:00:00", "kind": "e",
                    "severity": "info", "provider": "p", "model": "m",
                    "message": "old", "read": False}) + "\n",
        encoding="utf-8",
    )
    s = NotifyStore(str(p))
    # legacy naive ts 与 aware cutoff 比较不应抛 TypeError
    assert [i["id"] for i in s.list(since="2023-01-01T00:00:00Z")] == ["legacy"]
    assert s.list(since="2025-01-01T00:00:00Z") == []


def test_notifications_invalid_since_returns_400(tmp_path, monkeypatch):
    store = NotifyStore(str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)
    c = TestClient(gw.app)
    r = c.get("/api/ui/notifications", params={"since": "not-a-date"})
    assert r.status_code == 400, (r.status_code, r.text)
    # naive / Z 合法 since 均 200
    assert c.get("/api/ui/notifications", params={"since": "2020-01-01T00:00:00"}).status_code == 200
    assert c.get("/api/ui/notifications", params={"since": "2020-01-01T00:00:00Z"}).status_code == 200
    assert c.get("/api/ui/notifications", params={"since": "2020-01-01T00:00:00+00:00"}).status_code == 200


# ---------------------------------------------------------------- P2-2 租约


class _FakeBackend:
    def __init__(self, name: str, cfg: dict):
        self.name = name
        self.cfg = cfg
        self.online = False
        self.static = False
        self.proxy = None
        self.active = 0
        self.last_used = 0.0
        self.rps_cooldown_until = 0.0
        self.rps_last = 0.0

    def base(self) -> str:
        return "http://fake/v1"

    def headers(self) -> dict:
        return {}


def _rig(monkeypatch, tmp_path, name: str = "audit-cancel"):
    mgr = lm.LimitManager(state_path=str(tmp_path / "limits.json"))
    backend = _FakeBackend(name, {"limits": {"concurrency": 1}})

    async def fake_route(raw, ctx_hint=0, sid=None, exclude=None, **kw):
        return name, f"up-{name}", None

    async def fake_ensure(n, vision=False):
        return backend

    monkeypatch.setattr(gw, "_limits_mgr", lambda: mgr)
    monkeypatch.setattr(gw, "BACKENDS", {name: backend})
    monkeypatch.setattr(gw, "route", fake_route)
    monkeypatch.setattr(gw, "ensure", fake_ensure)
    return mgr, backend, name


def _bucket(mgr, name):
    return mgr._buckets[(name, "")]


def test_post_json_cancelled_releases_lease(monkeypatch, tmp_path):
    mgr, backend, name = _rig(monkeypatch, tmp_path)

    async def boom(*a, **k):
        raise asyncio.CancelledError()

    monkeypatch.setattr(gw, "_upstream_post", boom)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gw._post_json_with_retry(
            "/chat/completions", {"model": "m", "messages": []}, None, "m", 0))
    assert _bucket(mgr, name).in_flight() == 0
    assert backend.active == 0


def test_post_json_non_http_error_releases_lease(monkeypatch, tmp_path):
    mgr, backend, name = _rig(monkeypatch, tmp_path)

    async def boom(*a, **k):
        raise ValueError("unexpected")

    monkeypatch.setattr(gw, "_upstream_post", boom)
    with pytest.raises(ValueError):
        asyncio.run(gw._post_json_with_retry(
            "/chat/completions", {"model": "m", "messages": []}, None, "m", 0))
    assert _bucket(mgr, name).in_flight() == 0
    assert backend.active == 0


def test_post_json_policy_cancelled_releases_lease(monkeypatch, tmp_path):
    mgr, backend, name = _rig(monkeypatch, tmp_path)
    backend.cfg["retry"] = {"max": 2, "on": {"server": [{"kind": "retry", "wait_ms": 50}]}}

    async def fake_post(*a, **k):
        return httpx.Response(503, text="upstream down")

    async def fake_sleep(_):
        raise asyncio.CancelledError()

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    monkeypatch.setattr(gw.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(gw, "_pinned_model", lambda *a, **k: False)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gw._post_json_with_retry(
            "/chat/completions", {"model": "m", "messages": []}, None, "m", 0))
    assert _bucket(mgr, name).in_flight() == 0
    assert backend.active == 0


def test_open_stream_cancelled_releases_lease_and_active(monkeypatch, tmp_path):
    mgr, backend, name = _rig(monkeypatch, tmp_path)

    async def boom(*a, **k):
        raise asyncio.CancelledError()

    monkeypatch.setattr(gw, "_upstream_open_stream", boom)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gw._open_stream_with_retry(
            "/chat/completions", {"model": "m", "messages": [], "stream": True}, None, "m", 0))
    assert _bucket(mgr, name).in_flight() == 0
    assert backend.active == 0


def test_open_stream_error_body_cancelled_releases_lease(monkeypatch, tmp_path):
    mgr, backend, name = _rig(monkeypatch, tmp_path)

    class _FakeClient:
        async def aclose(self):
            pass

    class _Resp:
        status_code = 503
        headers = {}
        text = ""

        async def aread(self):
            raise asyncio.CancelledError()

    async def fake_open(*a, **k):
        return _FakeClient(), _Resp()

    monkeypatch.setattr(gw, "_upstream_open_stream", fake_open)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gw._open_stream_with_retry(
            "/chat/completions", {"model": "m", "messages": [], "stream": True}, None, "m", 0))
    assert _bucket(mgr, name).in_flight() == 0
    assert backend.active == 0