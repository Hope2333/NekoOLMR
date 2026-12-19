"""T6 提供者绕行四态（proxy_mode）：inherit/direct/always/on_error。

用 httpx.MockTransport 模拟上游，验证 D3 四态、P2 重试边界、P6 proxy URL 校验、
net_bypass_retries 指标暴露，以及既有 hedge cap 语义不被破坏。
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw

PM = gw._proxy_mode
PROXY = "http://127.0.0.1:7890"


class FakeBackend:
    def __init__(self, name: str = "p", cfg: dict | None = None, online: bool = True):
        self.name = name
        self.cfg = dict(cfg or {})
        self.online = online
        self.active = 0
        self.last_used = 0.0

    @property
    def proxy(self) -> str | None:
        if not self.online:
            return None
        return self.cfg.get("proxy") or None

    def base(self) -> str:
        return "http://up.example/v1"

    def headers(self) -> dict[str, str]:
        return {}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(gw, "REG", {"settings": {"net_proxy_mode": "inherit"}})
    PM._NET_BYPASS_RETRIES.clear()
    asyncio.run(gw._close_pool())
    yield
    asyncio.run(gw._close_pool())


def _install_mock(monkeypatch, route):
    """拦截 gw.httpx.AsyncClient：记录 proxy 实参，注入 MockTransport 路由。"""
    seen: list[str | None] = []
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        proxy = kwargs.pop("proxy", None)
        seen.append(proxy)
        transport = httpx.MockTransport(lambda req: route(req, proxy))
        return real(*args, transport=transport, **kwargs)

    monkeypatch.setattr(gw.httpx, "AsyncClient", factory)
    return seen


def _ok(req, proxy):
    return httpx.Response(200, json={"ok": True, "proxy_seen": proxy})


# --------------------------------------------------------------------------- #
# inherit / direct / always
# --------------------------------------------------------------------------- #


def test_inherit_with_and_without_proxy(monkeypatch):
    seen = _install_mock(monkeypatch, _ok)

    async def run():
        with_p = FakeBackend("p1", {"proxy": PROXY})
        no_p = FakeBackend("p2", {})
        await gw._upstream_post(with_p, "/chat", {"x": 1})
        await gw._upstream_post(no_p, "/chat", {"x": 1})

    asyncio.run(run())
    assert seen == [PROXY, None]


def test_direct_ignores_cfg_proxy(monkeypatch):
    seen = _install_mock(monkeypatch, _ok)
    backend = FakeBackend("p-direct", {"proxy": PROXY, "proxy_mode": "direct"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {"x": 1})

    resp = asyncio.run(run())
    assert resp.status_code == 200
    assert seen == [None]
    assert resp.json()["proxy_seen"] is None


def test_always_routes_through_proxy(monkeypatch):
    seen = _install_mock(monkeypatch, _ok)
    backend = FakeBackend("p-always", {"proxy": PROXY, "proxy_mode": "always"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {"x": 1})

    resp = asyncio.run(run())
    assert resp.status_code == 200
    assert seen == [PROXY]
    assert resp.json()["proxy_seen"] == PROXY


def test_always_without_proxy_is_config_error_and_400(monkeypatch):
    _install_mock(monkeypatch, _ok)
    backend = FakeBackend("p-always", {"proxy_mode": "always"})

    async def run():
        await gw._upstream_post(backend, "/chat", {"x": 1})

    with pytest.raises(PM.ProxyConfigError) as ei:
        asyncio.run(run())
    assert "always" in str(ei.value) and "proxy" in str(ei.value)

    bad = gw._validate_online_cfg(
        {"backend": "online", "base_url": "https://api.example.com/v1", "proxy_mode": "always"}, False
    )
    assert bad.status_code == 400
    assert "proxy" in json.loads(bad.body)["error"]


def test_enum_and_proxy_url_validation_p6(monkeypatch):
    _install_mock(monkeypatch, _ok)
    bad_mode = gw._validate_online_cfg(
        {"backend": "online", "base_url": "https://api.example.com/v1", "proxy_mode": "free-text"}, False
    )
    assert bad_mode.status_code == 400
    assert "proxy_mode" in json.loads(bad_mode.body)["error"]

    bad_url = gw._validate_online_cfg(
        {"backend": "online", "base_url": "https://api.example.com/v1", "proxy": "ftp://x:1"}, False
    )
    assert bad_url.status_code == 400
    assert "http(s):// 或 socks5://" in json.loads(bad_url.body)["error"]

    backend = FakeBackend("p-url", {"proxy": "ftp://bad:1", "proxy_mode": "always"})

    async def run():
        await gw._upstream_post(backend, "/chat", {})

    with pytest.raises(PM.ProxyConfigError) as ei:
        asyncio.run(run())
    assert "http(s):// 或 socks5://" in str(ei.value)


def test_global_default_and_provider_override(monkeypatch):
    routed: list[str | None] = []

    def route(req, proxy):
        routed.append(proxy)
        return _ok(req, proxy)

    seen = _install_mock(monkeypatch, route)
    monkeypatch.setattr(gw, "REG", {"settings": {"net_proxy_mode": "direct"}})

    async def run():
        inherited = FakeBackend("p-inh", {"proxy": PROXY})
        explicit_inherit = FakeBackend("p-inh2", {"proxy": PROXY, "proxy_mode": "inherit"})
        overridden = FakeBackend("p-ovr", {"proxy": PROXY, "proxy_mode": "always"})
        local = FakeBackend("local", {"proxy": PROXY, "proxy_mode": "always"}, online=False)
        await gw._upstream_post(inherited, "/chat", {})
        await gw._upstream_post(explicit_inherit, "/chat", {})
        await gw._upstream_post(overridden, "/chat", {})
        await gw._upstream_post(local, "/chat", {})

    asyncio.run(run())
    assert routed == [None, None, PROXY, None]
    assert seen == [None, PROXY]  # 池复用：每种 proxy 只创建一次 client


# --------------------------------------------------------------------------- #
# on_error：仅连接级失败重试一次（P2）
# --------------------------------------------------------------------------- #


def test_on_error_direct_success_no_retry(monkeypatch):
    seen = _install_mock(monkeypatch, _ok)
    backend = FakeBackend("p-oe", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {})

    resp = asyncio.run(run())
    assert resp.status_code == 200
    assert seen == [None]
    assert PM.bypass_retries() == {"total": 0, "by_provider": {}}


def test_on_error_connect_error_retries_via_proxy_success(monkeypatch):
    def route(req, proxy):
        if proxy is None:
            raise httpx.ConnectError("dns resolution failed", request=req)
        return _ok(req, proxy)

    seen = _install_mock(monkeypatch, route)
    backend = FakeBackend("p-agnes", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {"x": 1})

    resp = asyncio.run(run())
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "proxy_seen": PROXY}
    assert seen == [None, PROXY]
    stats = PM.bypass_retries()
    assert stats["total"] == 1
    assert stats["by_provider"]["p-agnes"] == 1


def test_on_error_both_fail_attributes_original_direct_error(monkeypatch):
    def route(req, proxy):
        if proxy is None:
            raise httpx.ConnectError("direct boom", request=req)
        raise httpx.ConnectError("proxy boom", request=req)

    seen = _install_mock(monkeypatch, route)
    backend = FakeBackend("p-both", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        await gw._upstream_post(backend, "/chat", {})

    with pytest.raises(httpx.ConnectError) as ei:
        asyncio.run(run())
    assert "direct boom" in str(ei.value)
    assert "proxy boom" not in str(ei.value)
    assert seen == [None, PROXY]
    assert PM.bypass_retries()["by_provider"]["p-both"] == 1


def test_on_error_read_timeout_not_retried(monkeypatch):
    def route(req, proxy):
        raise httpx.ReadTimeout("slow upstream", request=req)

    seen = _install_mock(monkeypatch, route)
    backend = FakeBackend("p-rt", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        await gw._upstream_post(backend, "/chat", {})

    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(run())
    assert seen == [None]
    assert PM.bypass_retries()["total"] == 0


@pytest.mark.parametrize("status", [400, 500])
def test_on_error_http_error_not_retried(monkeypatch, status):
    def route(req, proxy):
        return httpx.Response(status, json={"error": "upstream"})

    seen = _install_mock(monkeypatch, route)
    backend = FakeBackend(f"p-{status}", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {})

    resp = asyncio.run(run())
    assert resp.status_code == status
    assert seen == [None]
    assert PM.bypass_retries()["total"] == 0


def test_net_bypass_retries_exposed_in_metrics_and_overview(monkeypatch):
    def route(req, proxy):
        if proxy is None:
            raise httpx.ConnectError("no route", request=req)
        return _ok(req, proxy)

    _install_mock(monkeypatch, route)
    backend = FakeBackend("p-metrics", {"proxy": PROXY, "proxy_mode": "on_error"})

    async def run():
        return await gw._upstream_post(backend, "/chat", {})

    assert asyncio.run(run()).status_code == 200
    client = TestClient(gw.app)
    r = client.get("/api/ui/metrics")
    assert r.status_code == 200
    counted = r.json()["retry"]["net_bypass_retries"]
    assert counted["total"] == 1
    assert counted["by_provider"]["p-metrics"] == 1
    assert gw._metrics_agg(86400)["retry"]["net_bypass_retries"] == counted


# --------------------------------------------------------------------------- #
# 既有 hedge 上限语义保持（代表用例）
# --------------------------------------------------------------------------- #


def test_hedge_launch_cap_preserved(monkeypatch):
    async def fake_post(backend, path, payload, absolute=False):
        return httpx.Response(429, content=b"{}", headers={"content-type": "application/json"})

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    resp, launched = asyncio.run(
        gw._hedge_post_json(None, "/x", {}, 3, 0.001, max_wall_s=5, max_launches=2)
    )
    assert resp is not None and resp.status_code == 429
    assert launched == 2
