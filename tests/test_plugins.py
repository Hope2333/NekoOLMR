#!/usr/bin/env python3
"""可选插件框架 + NekoRouter 插件（/zen 反代、配置、门禁）。"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
import gateway.plugin_nekorouter as nr


@pytest.fixture()
def client(monkeypatch):
    reg = {"providers": {}, "plugins": {}}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    return TestClient(gw.app), reg


class FakeClient:
    def __init__(self):
        self.closed = 0

    async def aclose(self):
        self.closed += 1


class FakeStream:
    def __init__(self):
        self.status_code = 200
        self.headers = {"content-type": "text/event-stream", "transfer-encoding": "chunked"}

    async def aiter_raw(self):
        for chunk in (b"data: a\n\n", b"data: [DONE]\n\n"):
            yield chunk

    async def aclose(self):
        pass


def _enable(client):
    c, reg = client
    r = c.post("/api/ui/plugins", json={"id": "nekorouter", "enabled": True})
    assert r.status_code == 200, r.text
    assert reg["plugins"]["nekorouter"]["enabled"] is True


def test_list_and_toggle(client):
    c, reg = client
    data = c.get("/api/ui/plugins").json()["plugins"]
    assert {p["id"] for p in data} == {"nekorouter", "wsprobe"}
    assert data[0]["enabled"] is False
    r = c.post("/api/ui/plugins", json={"id": "nekorouter", "enabled": True})
    assert r.status_code == 200
    assert reg["plugins"]["nekorouter"]["enabled"] is True
    assert c.get("/api/ui/plugins").json()["plugins"][0]["enabled"] is True
    r = c.post("/api/ui/plugins", json={"id": "nope", "enabled": True})
    assert r.status_code == 404


def test_disabled_gate(client):
    c, _ = client
    assert c.get("/api/plugins/nekorouter/status").status_code == 503
    assert c.get("/zen/v1/models").status_code == 503
    body = c.get("/zen/v1/models").json()
    assert body["error"]["type"] == "neko.plugin_disabled"


def test_status_and_config_persist(client, monkeypatch):
    c, reg = client
    _enable(client)
    async def fake_models(cfg):
        return {"ok": True, "status": 200, "ms": 42, "count": 2, "models": [{"id": "big-pickle", "free": True}]}
    monkeypatch.setattr(nr, "fetch_models", fake_models)
    r = c.post("/api/plugins/nekorouter/test", headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["count"] == 2
    r = c.post("/api/plugins/nekorouter/config", json={"upstream_base": "https://example.test/zen/v1", "proxy": ""})
    assert r.status_code == 200, r.text
    assert reg["plugins"]["nekorouter"]["config"]["upstream_base"] == "https://example.test/zen/v1"
    assert reg["plugins"]["nekorouter"]["config"]["proxy"] == ""
    assert c.get("/api/plugins/nekorouter/status").json()["config"]["upstream"]["base"] == "https://example.test/zen/v1"
    bad = c.post("/api/plugins/nekorouter/config", json={"proxy": "ftp://x"})
    assert bad.status_code == 400


def test_forward_non_stream(client, monkeypatch):
    c, _ = client
    _enable(client)
    seen = {}

    async def fake_open(cfg, **kw):
        seen.update(kw)
        resp = httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})
        return FakeClient(), resp

    monkeypatch.setattr(nr, "open_upstream", fake_open)
    r = c.post("/zen/v1/chat/completions", json={"model": "big-pickle", "messages": []})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert seen["tail"] == "v1/chat/completions"
    assert seen["model"] == "big-pickle"
    assert seen["method"] == "POST"


def test_forward_stream(client, monkeypatch):
    c, _ = client
    _enable(client)

    async def fake_open(cfg, **kw):
        return FakeClient(), FakeStream()

    monkeypatch.setattr(nr, "open_upstream", fake_open)
    r = c.post("/zen/v1/chat/completions", json={"model": "x-free", "stream": True})
    assert r.status_code == 200
    assert "data: [DONE]" in r.text
    assert "transfer-encoding" not in {k.lower() for k in r.headers}


def test_free_model_selection(client, monkeypatch):
    c, _ = client
    _enable(client)
    seen = {}

    async def fake_open(cfg, **kw):
        seen.update(kw)
        return FakeClient(), httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    monkeypatch.setattr(nr, "open_upstream", fake_open)
    c.get("/zen/v1/models")
    assert seen["model"] is None
    assert nr.is_free_model("big-pickle") and nr.is_free_model("x-free") and not nr.is_free_model("gpt-5")
    assert nr.canonical_headers({"api_key": "public", "opencode_version": "1.2.3"}, model="x-free")["Authorization"] == "Bearer public"
    assert nr.canonical_headers({"api_key": "sk-x", "opencode_version": "1.2.3"}, model="gpt-5")["Authorization"] == "Bearer sk-x"

def test_upstream_url_dedupes_v1() -> None:
    from gateway import plugin_nekorouter as nr

    cfg = {"upstream_base": "https://opencode.ai/zen/v1"}
    assert nr.upstream_url(cfg, "v1/models") == "https://opencode.ai/zen/v1/models"
    assert nr.upstream_url(cfg, "v1/chat/completions") == "https://opencode.ai/zen/v1/chat/completions"
    assert nr.upstream_url(cfg, "models") == "https://opencode.ai/zen/v1/models"


def test_status_upstream_exposes_timeout_s(client, monkeypatch):
    """P2-9：status/stats_view 的 upstream 必须带真实 timeout_s，打开再保存不重置为 300。"""
    c, reg = client
    _enable(client)

    async def fake_models(cfg):
        return {"ok": True, "status": 200, "ms": 1, "count": 0, "models": []}

    monkeypatch.setattr(nr, "fetch_models", fake_models)
    r = c.post("/api/plugins/nekorouter/config", json={"timeout_s": 42})
    assert r.status_code == 200, r.text
    assert reg["plugins"]["nekorouter"]["config"]["timeout_s"] == 42
    st = c.get("/api/plugins/nekorouter/status").json()["config"]
    assert st["upstream"]["timeout_s"] == 42
    cfg = c.get("/api/plugins/nekorouter/config").json()["config"]
    assert cfg["timeout_s"] == 42


def test_stats_view_timeout_s_default_and_custom():
    default_cfg = nr.cfg_of({})
    assert nr.stats_view(default_cfg)["upstream"]["timeout_s"] == 300
    custom = nr.cfg_of({"plugins": {"nekorouter": {"config": {"timeout_s": 77}}}})
    assert nr.stats_view(custom)["upstream"]["timeout_s"] == 77
