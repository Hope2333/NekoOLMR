#!/usr/bin/env python3
"""规则管理器端点测试（/api/ui/rules）：预设识别、预设应用、手工写入、校验与清空。"""

from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw

INSTANT = {
    "max": -1,
    "ignore_retry_after": True,
    "on": {
        "rate_limit": [{"kind": "retry", "wait_ms": 0}],
        "server": [{"kind": "retry", "wait_ms": 0}],
        "timeout": [{"kind": "retry", "wait_ms": 0}],
    },
}

BASE = {
    "providers": {
        "p-inst": {"id": "p-inst", "models": {"m1": {"backend": "online"}}, "retry": copy.deepcopy(INSTANT)},
        "p-hedge": {
            "id": "p-hedge",
            "models": {"m2": {"backend": "online"}},
            "retry": dict(copy.deepcopy(INSTANT), hedge={"n": 2, "delay_ms": 300}),
        },
        "p-plain": {"id": "p-plain", "models": {"m3": {"backend": "online"}}},
    }
}


@pytest.fixture()
def client(monkeypatch):
    reg = copy.deepcopy(BASE)
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    return TestClient(gw.app), reg


def test_view_lists_providers_and_presets(client):
    c, _ = client
    r = c.get("/api/ui/rules")
    assert r.status_code == 200
    data = r.json()
    by_id = {p["id"]: p for p in data["providers"]}
    assert by_id["p-inst"]["preset"] == "instant"
    assert by_id["p-hedge"]["preset"] == "hedged"
    assert by_id["p-plain"]["preset"] == ""
    assert set(data["presets"]) == {"instant", "accelerate", "hedged", "backoff", "off"}
    assert "opencode" in data["client_note"]


def test_apply_preset_hedged(client):
    c, reg = client
    r = c.post("/api/ui/rules", json={"op": "apply", "provider": "p-plain", "preset": "hedged"})
    assert r.status_code == 200, r.text
    assert reg["providers"]["p-plain"]["retry"]["hedge"] == {"n": 2, "delay_ms": 300}
    assert reg["providers"]["p-plain"]["retry"]["max"] == -1
    assert r.json()["preset"] == "hedged"


def test_apply_preset_off(client):
    c, reg = client
    r = c.post("/api/ui/rules", json={"op": "apply", "provider": "p-inst", "preset": "off"})
    assert r.status_code == 200
    assert reg["providers"]["p-inst"]["retry"]["max"] == 0


def test_set_provider_manual(client):
    c, reg = client
    r = c.post(
        "/api/ui/rules",
        json={
            "op": "set-provider",
            "provider": "p-plain",
            "retry": {"max": -1, "on": {"rate_limit": [{"kind": "retry", "wait_ms": 5}]}},
            "limits": {"rpm": 60},
        },
    )
    assert r.status_code == 200, r.text
    assert reg["providers"]["p-plain"]["retry"]["on"]["rate_limit"][0]["wait_ms"] == 5
    assert reg["providers"]["p-plain"]["limits"] == {"rpm": 60}


def test_validation_errors(client):
    c, _ = client
    assert c.post("/api/ui/rules", json={"op": "apply", "provider": "nope", "preset": "instant"}).status_code == 404
    assert c.post("/api/ui/rules", json={"op": "apply", "provider": "p-plain", "preset": "wat"}).status_code == 400
    assert c.post("/api/ui/rules", json={"op": "wat", "provider": "p-plain"}).status_code == 400
    bad_cls = c.post(
        "/api/ui/rules",
        json={"op": "set-provider", "provider": "p-plain", "retry": {"on": {"nope": [{"kind": "retry"}]}}},
    )
    assert bad_cls.status_code == 400 and "未知错误类" in bad_cls.json()["error"]
    bad_act = c.post(
        "/api/ui/rules",
        json={"op": "set-provider", "provider": "p-plain", "retry": {"on": {"rate_limit": [{"kind": "boom"}]}}},
    )
    assert bad_act.status_code == 400 and "未知动作" in bad_act.json()["error"]
    bad_hedge = c.post(
        "/api/ui/rules",
        json={"op": "set-provider", "provider": "p-plain", "retry": {"hedge": {"n": 9}}},
    )
    assert bad_hedge.status_code == 400 and "2..4" in bad_hedge.json()["error"]
    empty = c.post("/api/ui/rules", json={"op": "set-provider", "provider": "p-plain"})
    assert empty.status_code == 400


def test_clear_provider(client):
    c, reg = client
    r = c.post("/api/ui/rules", json={"op": "clear-provider", "provider": "p-inst"})
    assert r.status_code == 200
    assert "retry" not in reg["providers"]["p-inst"]


def test_preset_roundtrip_matches_engine(client):
    """预设写入后能被 PolicyEngine 识别为不限次数（语义闭环）。"""
    from gateway.policy import PolicyEngine

    c, reg = client
    c.post("/api/ui/rules", json={"op": "apply", "provider": "p-plain", "preset": "instant"})
    eng = PolicyEngine({"retry": reg["providers"]["p-plain"]["retry"]})
    assert eng.actions_for("rate_limit", attempt=10_000) == [{"kind": "retry", "wait_ms": 0}]
    assert json.dumps(reg["providers"]["p-plain"]["retry"])  # JSON 可序列化


def test_provider_rule_inherits_and_overrides_are_cleared(tmp_path, monkeypatch):
    """改提供者规则后：镜像子条目继承新值，且不再残留子级 retry 覆盖（防反向压过）。"""
    from gateway.registry import Registry

    data = copy.deepcopy(BASE)
    data["models"] = {}
    for pid, p in data["providers"].items():
        p["base_url"] = "http://x"
        p["key_path"] = "~/.secrets/k"
        for child in list(p.get("models", {})):
            p["models"][child] = {"retry": copy.deepcopy(INSTANT)}
            data["models"][child] = {
                "backend": "online", "base_url": "http://x", "key_path": "~/.secrets/k",
                "retry": copy.deepcopy(INSTANT),
            }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(data))
    reg = Registry(str(path), json.loads(path.read_text()))
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "BACKENDS", {})

    c = TestClient(gw.app)
    r = c.post("/api/ui/rules", json={"op": "apply", "provider": "p-hedge", "preset": "hedged"})
    assert r.status_code == 200, r.text

    disk = json.loads(path.read_text())
    child_cfg = disk["models"]["m2"]
    assert child_cfg["retry"]["hedge"] == {"n": 2, "delay_ms": 300}
    assert "retry" not in (disk["providers"]["p-hedge"]["models"]["m2"] or {})



def test_rule_sources_provider_and_default(client):
    """来源标注：provider 层写了 → provider；清空后 → default（无全局时）。"""
    c, reg = client
    view = c.get("/api/ui/rules").json()
    row = next(p for p in view["providers"] if p["id"] == "p-inst")
    assert row["sources"]["retry"] == "provider"
    assert row["child_overrides"]["retry"] == 0

    r = c.post("/api/ui/rules", json={"op": "clear-provider", "provider": "p-inst"})
    assert r.status_code == 200
    view = c.get("/api/ui/rules").json()
    row = next(p for p in view["providers"] if p["id"] == "p-inst")
    assert row["sources"]["retry"] == "default"

    r = c.post("/api/ui/rules", json={"op": "apply", "provider": "p-inst", "preset": "instant"})
    assert r.status_code == 200
    row = next(p for p in c.get("/api/ui/rules").json()["providers"] if p["id"] == "p-inst")
    assert row["sources"]["retry"] == "provider"


def test_rule_sources_team_pill(client, monkeypatch):
    """团组来源：团组自身写了 retry → team；未写 → default。"""
    c, reg = client
    reg["teams"] = {
        "team-a": {"id": "team-a", "kind": "policy", "members": [], "retry": {"max": 1}},
        "team-b": {"id": "team-b", "kind": "policy", "members": []},
    }
    view = c.get("/api/ui/teams").json()
    teams = view["teams"]
    items = teams if isinstance(teams, list) else list(teams.values())
    by_id = {t["id"]: t for t in items}
    assert by_id["team-a"]["rule_sources"]["retry"] == "team"
    assert by_id["team-b"]["rule_sources"]["retry"] == "default"
