#!/usr/bin/env python3
"""局域网访问开关（设置 → 系统 → 开放到局域网）：Host/来源校验 + bool 设置热生效。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


def test_bool_coerce():
    item = {"key": "lan_access", "label": "开放到局域网", "type": "bool", "default": False}
    assert gw._coerce_setting(item, True) is True
    assert gw._coerce_setting(item, False) is False
    for raw in ("1", "true", "on", "YES", " True "):
        assert gw._coerce_setting(item, raw) is True
    for raw in ("0", "false", "off", "no", "", 0, 1):
        got = gw._coerce_setting(item, raw)
        assert isinstance(got, bool)
        assert got is (raw in (1,))
    with pytest.raises(ValueError):
        gw._coerce_setting(item, "maybe")


def test_spec_contains_lan_access():
    items = {i["key"]: i for i in gw._SETTINGS_SPEC}
    assert "lan_access" in items
    it = items["lan_access"]
    assert it["group"] == "system" and it["type"] == "bool" and it["default"] is False


def test_settings_api_hot_toggle_lan_access(monkeypatch):
    reg = {"providers": {}, "idle_seconds": 300}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    monkeypatch.setattr(gw, "LAN_ACCESS", False)
    c = TestClient(gw.app)
    r = c.post("/api/ui/settings", json={"changes": {"lan_access": True}})
    assert r.status_code == 200, r.text
    assert r.json()["applied"]["lan_access"] is True
    assert gw.LAN_ACCESS is True
    assert reg["settings"]["lan_access"] is True
    view = c.get("/api/ui/settings").json()
    items = {i["key"]: i for g in view["groups"] for i in g["items"] if g["id"] == "system"}
    assert items["lan_access"]["value"] is True
    r2 = c.post("/api/ui/settings", json={"changes": {"lan_access": False}})
    assert r2.status_code == 200 and gw.LAN_ACCESS is False


def test_lan_handles_stale_saved_value_strings():
    """持久化里若存的是字符串 \"true\"/\"false\" 也能正确还原。"""
    item = {"key": "lan_access", "label": "开放到局域网", "type": "bool", "default": False}
    assert gw._coerce_setting(item, "false") is False
    assert gw._coerce_setting(item, "true") is True


@pytest.mark.parametrize("addr,loop", [
    ("127.0.0.1", True), ("127.0.0.2", True), ("::1", True), ("[::1]", True),
    ("testclient", True), ("localhost", True), (None, True),
    ("192.168.1.5", False), ("10.0.0.9", False), ("8.8.8.8", False),
])
def test_is_loopback_addr(addr, loop):
    assert gw._is_loopback_addr(addr) is loop


@pytest.mark.parametrize("addr,lan", [
    ("192.168.1.5", True), ("10.0.0.9", True), ("172.16.3.4", True),
    ("169.254.1.1", True), ("fd12::1", True), ("127.0.0.1", True),
    ("8.8.8.8", False), ("2001:4860::1", False), ("not-an-ip", False), (None, False),
])
def test_is_lan_addr(addr, lan):
    assert gw._is_lan_addr(addr) is lan


def test_remote_client_blocked_when_lan_off(monkeypatch):
    monkeypatch.setattr(gw, "LAN_ACCESS", False)
    c = TestClient(gw.app, client=("192.168.1.5", 50000))
    r = c.get("/api/ui/billing", headers={"host": "192.168.1.5:8100"})
    assert r.status_code == 403
    assert "局域网访问未开启" in r.json()["error"]


def test_remote_client_allowed_when_lan_on(monkeypatch):
    monkeypatch.setattr(gw, "LAN_ACCESS", True)
    c = TestClient(gw.app, client=("192.168.1.5", 50000))
    r = c.get("/api/ui/billing", headers={"host": "192.168.1.5:8100"})
    assert r.status_code == 200
    r2 = c.get("/api/ui/billing", headers={"host": "myhost.local:8100"})
    assert r2.status_code == 200
    r3 = c.get("/api/ui/billing", headers={"host": "evil.example.com"})
    assert r3.status_code == 403 and "Host 不允许" in r3.json()["error"]


def test_public_remote_blocked_even_when_lan_on(monkeypatch):
    monkeypatch.setattr(gw, "LAN_ACCESS", True)
    c = TestClient(gw.app, client=("8.8.8.8", 50000))
    r = c.get("/api/ui/billing", headers={"host": "192.168.1.5:8100"})
    assert r.status_code == 403 and "来源地址不允许" in r.json()["error"]


def test_loopback_client_always_allowed(monkeypatch):
    monkeypatch.setattr(gw, "LAN_ACCESS", False)
    c = TestClient(gw.app)
    r = c.get("/health", headers={"host": "127.0.0.1:8100"})
    assert r.status_code == 200
    r2 = c.get("/health", headers={"host": "localhost:8100"})
    assert r2.status_code == 200
    r3 = c.get("/health", headers={"host": "evil.example.com"})
    assert r3.status_code == 403
