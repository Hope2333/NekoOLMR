"""Round 3 安全回归：SSRF/密钥外发、插件 SSRF、CSRF content-type、webhook、symlink、Host。"""
from __future__ import annotations

import asyncio
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
import gateway.notify as notify
import gateway.plugin_nekorouter as nr
from gateway.registry import Registry


def _reg(tmp_path, providers=None):
    data = {"version": 1, "models": {}, "default": "x", "providers": providers or {}}
    return Registry(tmp_path / "registry.json", data)


class _AsyncBomb:
    def __init__(self, *a, **kw):
        raise AssertionError("SSRF 被拦截前不应创建 httpx.AsyncClient")


# --------------------------------------------------------------------------- #
# P0 #1: keys test / sync-models SSRF + 密钥外发
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("bad_base", [
    "http://169.254.169.254/latest",
    "http://127.0.0.1:8000/v1",
    "http://10.0.0.5/v1",
    "http://172.16.3.4/v1",
    "http://192.168.1.9/v1",
    "http://[::1]:8080/v1",
    "http://localhost:9000/v1",
    "http://metadata.google.internal/",
])
def test_keys_body_base_url_ssrf_blocked(tmp_path, monkeypatch, bad_base):
    reg = _reg(tmp_path)
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr("gateway.gateway._load_api_keys", lambda kp: ["sk-victim"])
    monkeypatch.setattr(gw.httpx, "AsyncClient", _AsyncBomb)
    c = TestClient(gw.app)
    for op in ("test", "sync-models"):
        r = c.post("/api/ui/keys", json={"op": op, "provider": "p1", "base_url": bad_base})
        assert r.status_code in (400, 403), (op, bad_base, r.text)


def test_keys_provider_private_base_url_blocked(tmp_path, monkeypatch):
    reg = _reg(tmp_path, {"p1": {
        "provider": "custom", "base_url": "http://10.0.0.5/v1", "key_path": "~/.secrets/k",
    }})
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: None)
    monkeypatch.setattr("gateway.gateway._load_api_keys", lambda kp: ["sk-victim"])
    monkeypatch.setattr(gw.httpx, "AsyncClient", _AsyncBomb)
    c = TestClient(gw.app)
    for op in ("test", "sync-models"):
        r = c.post("/api/ui/keys", json={"op": op, "provider": "p1"})
        assert r.status_code in (400, 403), (op, r.text)


def test_merge_upstream_filters_bad_model_ids(tmp_path, monkeypatch):
    reg = _reg(tmp_path)
    monkeypatch.setattr(gw, "REG", reg)
    items = [
        {"id": "ok-model", "output_modalities": ["text"]},
        {"id": "Qwen/Qwen3-8B", "output_modalities": ["text"]},
        {"id": "bad model", "output_modalities": ["text"]},
        {"id": "a/../../b", "output_modalities": ["text"]},
        {"id": "<script>", "output_modalities": ["text"]},
        {"id": "x" * 250, "output_modalities": ["text"]},
    ]
    added = gw._merge_upstream_models("p1", items)
    assert added == ["ok-model", "Qwen/Qwen3-8B"]
    assert "bad model" not in reg.models()


# --------------------------------------------------------------------------- #
# P1 #2: nekorouter 插件 SSRF + relay 不转发入站 Authorization
# --------------------------------------------------------------------------- #


@pytest.fixture()
def nr_client(monkeypatch):
    reg = {"providers": {}, "plugins": {}}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    c = TestClient(gw.app)
    r = c.post("/api/ui/plugins", json={"id": "nekorouter", "enabled": True})
    assert r.status_code == 200, r.text
    return c, reg


@pytest.mark.parametrize("bad", [
    "http://169.254.169.254/zen/v1",
    "http://127.0.0.1:7890/zen/v1",
    "http://10.0.0.1/zen/v1",
    "http://192.168.1.1/zen/v1",
    "http://[::1]:8080/zen/v1",
    "http://localhost/zen/v1",
    "ftp://example.com/zen/v1",
])
def test_neko_router_config_rejects_ssrf(nr_client, bad):
    c, reg = nr_client
    r = c.post("/api/plugins/nekorouter/config", json={"upstream_base": bad})
    assert r.status_code == 400, r.text
    assert "upstream_base" not in (reg.get("plugins", {}).get("nekorouter", {}).get("config") or {})


def test_neko_router_sanitize_rejects_private():
    with pytest.raises(ValueError):
        nr.sanitize_config({"upstream_base": "http://169.254.169.254/latest"})


def test_neko_router_does_not_forward_inbound_authorization(nr_client, monkeypatch):
    c, _ = nr_client
    seen = {}

    class FakeClient:
        async def aclose(self):
            pass

    async def fake_open(cfg, **kw):
        seen.update(kw)
        return FakeClient(), httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    monkeypatch.setattr(nr, "open_upstream", fake_open)
    r = c.post(
        "/zen/v1/chat/completions",
        headers={"Authorization": "Bearer client-secret"},
        json={"model": "big-pickle", "messages": []},
    )
    assert r.status_code == 200
    assert seen["inbound_auth"] is None
    hdr = nr.canonical_headers(
        {"api_key": "public", "opencode_version": "1"}, model="gpt-5",
        inbound_auth="Bearer client-secret",
    )
    assert "client-secret" not in hdr["Authorization"]


# --------------------------------------------------------------------------- #
# P1 #3: CSRF content-type 强制
# --------------------------------------------------------------------------- #


def test_csrf_write_endpoints_require_json_content_type():
    c = TestClient(gw.app)
    for path, body in (
        ("/api/ui/config/lint", '{"text":"{}"}'),
        ("/api/plugins/nekorouter/config", '{"upstream_base":"https://example.com"}'),
        ("/api/net/ip", "{}"),
    ):
        r = c.post(path, content=body, headers={"Content-Type": "text/plain"})
        assert r.status_code == 415, (path, r.status_code, r.text)
        r2 = c.post(path, content=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r2.status_code == 415, (path, r2.status_code, r2.text)
    ok = c.post("/api/ui/config/lint", json={"text": "{}"})
    assert ok.status_code == 200


def test_csrf_does_not_block_v1_upstream_protocol():
    from starlette.requests import Request
    from fastapi.responses import JSONResponse

    scope = {
        "type": "http", "method": "POST", "path": "/v1/chat/completions",
        "headers": [(b"content-type", b"text/plain")],
        "query_string": b"", "scheme": "http",
        "server": ("127.0.0.1", 8100), "client": ("127.0.0.1", 1234),
        "http_version": "1.1",
    }

    async def nxt(req):
        return JSONResponse({"ok": True})

    resp = asyncio.run(gw._csrf_json_write(Request(scope), nxt))
    assert resp.status_code == 200


# --------------------------------------------------------------------------- #
# P1 #5: webhook 盲 SSRF（判定函数；端到端见 test_notify）
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("bad", [
    "http://127.0.0.1:9000/hook",
    "http://169.254.169.254/latest",
    "http://10.0.0.1/hook",
    "http://172.16.0.1/hook",
    "http://192.168.1.1/hook",
    "http://[::1]/hook",
    "http://[fc00::1]/hook",
    "http://localhost/hook",
    "http://metadata.google.internal/hook",
    "ftp://example.com/hook",
])
def test_webhook_url_private_blocked(bad):
    assert notify.url_public_allowed(bad) is False


def test_webhook_url_public_allowed():
    assert notify.url_public_allowed("https://example.com/hook") is True
    assert notify.url_public_allowed("http://8.8.8.8/hook") is True


# --------------------------------------------------------------------------- #
# P2 #6: /outputs StaticFiles follow_symlink=False
# --------------------------------------------------------------------------- #


def test_outputs_mount_does_not_follow_symlinks():
    inner = gw.app
    if not hasattr(inner, "routes"):
        inner = next(
            c.cell_contents for c in (getattr(gw.app, "__closure__", None) or ())
            if hasattr(c.cell_contents, "routes")
        )
    routes = [r for r in inner.routes if getattr(r, "path", None) == "/outputs"]
    assert routes, "outputs mount 未注册"
    static_app = routes[0].app
    assert getattr(static_app, "follow_symlink", None) is False


# --------------------------------------------------------------------------- #
# P2 #7: testserver Host 仅 pytest 放行
# --------------------------------------------------------------------------- #


def test_testserver_only_allowed_under_pytest(monkeypatch):
    assert "testserver" in gw._allowed_hosts()
    c = TestClient(gw.app)
    assert c.get("/health").status_code == 200
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    assert "testserver" not in gw._allowed_hosts()
    assert c.get("/health").status_code == 403
