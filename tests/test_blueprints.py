#!/usr/bin/env python3
"""蓝图（blueprints）测试：内置清单、保存/删除、应用到提供者与团组、校验。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


@pytest.fixture()
def client(tmp_path, monkeypatch):
    reg = {
        "default": "m1",
        "models": {
            "m1": {"backend": "online", "base_url": "http://x/v1", "key_path": "~/k",
                   "retry": {"max": 0}, "ctx": 1000},
            "m2": {"backend": "online", "base_url": "http://x/v1", "key_path": "~/k", "ctx": 2000},
        },
        "image_models": {},
        "templates": {},
        "tool_mode": "inject",
        "providers": {
            "p1": {
                "id": "p1",
                "backend": "online",
                "base_url": "http://x/v1",
                "key_path": "~/k",
                "models": {
                    "m1": {"retry": {"max": 0}, "ctx": 1000},
                    "m2": {"ctx": 2000},
                },
            }
        },
        "teams": {
            "t1": {"kind": "policy", "members": [], "passthrough": True},
        },
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=2))
    from gateway.registry import load

    old = gw.REG
    monkeypatch.setattr(gw, "REG", load(str(path)))
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "_registry_backup", lambda: "")
    try:
        yield TestClient(gw.app), path
    finally:
        gw.REG = old


def _disk(path):
    return json.loads(path.read_text())


def test_view_lists_builtins_including_accelerate(client):
    c, _ = client
    r = c.get("/api/ui/blueprints")
    assert r.status_code == 200
    data = r.json()
    ids = {b["id"] for b in data["blueprints"]}
    assert {"instant", "accelerate", "hedged", "backoff", "cost-saver", "strict"} <= ids
    acc = next(b for b in data["blueprints"] if b["id"] == "accelerate")
    assert acc["builtin"] is True
    hedge = acc["retry"]["hedge"]
    assert hedge["n"] == 4 and hedge["delay_ms"] == 320 and hedge["max_parallel"] == 4
    assert acc["retry"]["budget"] == {"max_wall_s": 120, "max_waves": 120, "max_parallel": 4}


def test_save_and_delete_custom_blueprint(client):
    c, path = client
    spec = {"retry": {"max": -1, "hedge": {"n": 3, "delay_ms": 0, "adaptive": True}},
            "limits": {"rpm": 30}}
    r = c.post("/api/ui/blueprints", json={"op": "save", "name": "我的加速", "hint": "试", "spec": spec})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    assert bid and bid not in {"instant", "accelerate", "hedged", "backoff", "cost-saver", "strict"}
    disk = _disk(path)
    assert disk["blueprints"][bid]["limits"]["rpm"] == 30

    r2 = c.post("/api/ui/blueprints", json={"op": "delete", "id": bid})
    assert r2.status_code == 200
    assert bid not in _disk(path)["blueprints"]


def test_builtin_cannot_be_overwritten_or_deleted(client):
    c, _ = client
    r = c.post("/api/ui/blueprints", json={"op": "save", "id": "instant", "name": "x", "spec": {}})
    assert r.status_code == 400 and "内置" in r.json()["error"]
    r2 = c.post("/api/ui/blueprints", json={"op": "delete", "id": "accelerate"})
    assert r2.status_code == 400


def test_apply_provider_clears_child_overrides(client):
    c, path = client
    r = c.post("/api/ui/blueprints", json={"op": "apply-provider", "name": "p1", "blueprint": "accelerate"})
    assert r.status_code == 200, r.text
    disk = _disk(path)
    prov = disk["providers"]["p1"]
    assert prov["retry"]["hedge"]["n"] == 4 and prov["retry"]["hedge"]["delay_ms"] == 320
    assert "retry" not in prov["models"]["m1"]  # 子级覆盖被清掉，否则会压过提供者层
    assert prov["models"]["m2"]["ctx"] == 2000


def test_apply_team_writes_retry_limits_ctx_range(client):
    c, path = client
    r = c.post(
        "/api/ui/blueprints",
        json={"op": "apply-team", "name": "t1", "blueprint": "cost-saver"},
    )
    assert r.status_code == 200, r.text
    team = _disk(path)["teams"]["t1"]
    assert team["retry"] == {"max": 0}
    assert team["limits"]["rpm"] == 60

    # ctx_range 来自自定义蓝图
    spec = {"retry": {"max": -1}, "ctx_range": [8192, 131072]}
    c.post("/api/ui/blueprints", json={"op": "save", "name": "长文", "spec": spec})
    bid = [b for b in c.get("/api/ui/blueprints").json()["blueprints"] if not b["builtin"]][0]["id"]
    r2 = c.post("/api/ui/blueprints", json={"op": "apply-team", "name": "t1", "blueprint": bid})
    assert r2.status_code == 200
    assert _disk(path)["teams"]["t1"]["ctx_range"] == [8192, 131072]


def test_validate_rejects_bad_spec(client):
    c, _ = client
    bad = {"spec": {"retry": {"max": -5}}}
    r = c.post("/api/ui/blueprints", json=dict(bad, op="validate"))
    assert r.status_code == 400
    ok = {"spec": {"retry": {"max": -1, "hedge": {"n": 2, "adaptive": True,
                                                  "min_delay_ms": 150, "max_delay_ms": 900}},
                   "limits": {"tpm": 1000}}}
    r2 = c.post("/api/ui/blueprints", json=dict(ok, op="validate"))
    assert r2.status_code == 200, r2.text
    assert r2.json()["spec"]["retry"]["hedge"]["max_delay_ms"] == 900

def test_binding_visible_and_cleared(client):
    """蓝图绑定可视化：apply-provider 写入标记 → GET 可见；手动改规则后标记清除。"""
    cli, _ = client
    r = cli.post("/api/ui/blueprints", json={"op": "apply-provider", "blueprint": "accelerate", "name": "p1"})
    assert r.status_code == 200, r.text

    view = cli.get("/api/ui/blueprints").json()
    accel = next(b for b in view["blueprints"] if b["id"] == "accelerate")
    assert {"kind": "provider", "id": "p1"} in accel["applied_to"]

    rules = cli.get("/api/ui/rules").json()
    prov = next(p for p in rules["providers"] if p["id"] == "p1")
    assert prov["blueprint"] == "accelerate"

    # 手动改提供者规则 → 脱离蓝图
    r = cli.post("/api/ui/rules", json={"op": "set-provider", "provider": "p1", "retry": {"max": 1}})
    assert r.status_code == 200, r.text
    view2 = cli.get("/api/ui/blueprints").json()
    accel2 = next(b for b in view2["blueprints"] if b["id"] == "accelerate")
    assert {"kind": "provider", "id": "p1"} not in accel2["applied_to"]
    prov2 = next(p for p in cli.get("/api/ui/rules").json()["providers"] if p["id"] == "p1")
    assert prov2["blueprint"] == ""


def test_binding_team(client):
    cli, _ = client
    r = cli.post("/api/ui/blueprints", json={"op": "apply-team", "blueprint": "hedged", "name": "t1"})
    assert r.status_code == 200, r.text
    teams = cli.get("/api/ui/teams").json()["teams"]
    t1 = teams["t1"] if isinstance(teams, dict) else next(t for t in teams if t.get("id") == "t1")
    assert t1["blueprint"] == "hedged"
