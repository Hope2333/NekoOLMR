#!/usr/bin/env python3
"""系统设置端点（/api/ui/settings）：读取规格、热应用、校验、持久化。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


@pytest.fixture()
def client(monkeypatch):
    reg = {"providers": {}, "idle_seconds": 300}
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    for name, val in (
        ("METRICS_MAX", 4000), ("METRICS_FLUSH_MIN_S", 30.0),
        ("SESSION_SEEN_TTL", 1800.0), ("TEAM_PROBE_COOLDOWN", 300.0),
        ("MODEL_HIDE_AFTER", 3), ("MODEL_HIDE_TTL_S", 600.0),
        ("T1_RESERVE_MIB", 384), ("IDLE", 300.0),
    ):
        monkeypatch.setattr(gw, name, val)
    return TestClient(gw.app), reg


def test_view_returns_groups_and_spec(client):
    c, _ = client
    r = c.get("/api/ui/settings")
    assert r.status_code == 200
    data = r.json()
    assert {"system", "local"} <= {g["id"] for g in data["groups"]}
    items = {i["key"]: i for g in data["groups"] for i in g["items"]}
    assert items["metrics_max"]["value"] == 4000
    assert items["metrics_max"]["min"] == 200 and items["metrics_max"]["max"] == 50000
    assert data["values"]["idle_seconds"] == 300.0


def test_apply_hot_and_persist(client):
    c, reg = client
    r = c.post("/api/ui/settings", json={"changes": {"metrics_max": 5000, "model_hide_after": 5}})
    assert r.status_code == 200, r.text
    assert gw.METRICS_MAX == 5000
    assert gw.MODEL_HIDE_AFTER == 5
    assert reg["settings"] == {"metrics_max": 5000, "model_hide_after": 5}
    assert r.json()["values"]["metrics_max"] == 5000


def test_apply_idle_seconds_updates_global_and_registry(client):
    c, reg = client
    r = c.post("/api/ui/settings", json={"changes": {"idle_seconds": 600}})
    assert r.status_code == 200, r.text
    assert gw.IDLE == 600.0
    assert reg["idle_seconds"] == 600
    assert "idle_seconds" not in reg.get("settings", {})  # 单源：不落 settings 副本


def test_reject_unknown_out_of_range_and_empty(client):
    c, reg = client
    assert c.post("/api/ui/settings", json={"changes": {"nope": 1}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"metrics_max": 999999}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {"metrics_max": 10}}).status_code == 400
    assert c.post("/api/ui/settings", json={"changes": {}}).status_code == 400
    assert reg.get("settings") is None


def test_persisted_settings_applied_on_startup(client, monkeypatch):
    c, reg = client
    # 旧版曾把 idle_seconds 存进 settings；现在该副本被忽略（顶层为真源）。
    reg["settings"] = {"metrics_max": 4500, "idle_seconds": 900}
    monkeypatch.setattr(gw, "METRICS_MAX", 4000)
    idle_before = gw.IDLE
    gw._apply_persisted_settings()
    assert gw.METRICS_MAX == 4500
    assert gw.IDLE == idle_before  # 顶层 idle_seconds 才生效，settings 副本被忽略
