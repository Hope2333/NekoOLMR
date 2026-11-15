#!/usr/bin/env python3
"""t15 团组页后端面测试：/api/ui/teams 三 op + 探活回写 + GP 透传别名。

上游 seam 走 fake（monkeypatch _probe_online / BACKENDS / REG / MODELS），
TestClient(gw.app) 不进入 with（不触发 lifespan，不 spawn llama 子进程）。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import gp_scope


TID = "gem"
M1, M2 = "gem-a", "gem-b"


def _reg() -> dict[str, Any]:
    return {
        "teams": {TID: {"kind": "gp", "passthrough": False, "members": [
            {"ref": f"model:{M1}"}, {"ref": f"model:{M2}"}]}},
        "models": {M1: {"ctx": 32768}, M2: {"ctx": 65536}},
    }


# ---- GP 透传别名（整体面 /v1/models 计数随 passthrough 变化） ----------------


def test_passthrough_off_keeps_main_listing_unchanged(monkeypatch):
    monkeypatch.setattr(gw, "REG", _reg())
    monkeypatch.setattr(gw, "MODELS", {"other": {"ctx": 1024}})
    ids = [d["id"] for d in TestClient(gw.app).get("/v1/models").json()["data"]]
    assert ids == ["other"]  # passthrough=False → 无透传卡


def test_passthrough_on_extends_main_listing(monkeypatch):
    reg = _reg()
    reg["teams"][TID]["passthrough"] = True
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", {"other": {"ctx": 1024}})
    ids = [d["id"] for d in TestClient(gw.app).get("/v1/models").json()["data"]]
    assert ids == ["other", f"GP/{TID}"]
    assert not any(i in ids for i in (M1, M2))  # 成员名仍不外泄


# ---- 团队编辑白名单 ----------------------------------------------------------


def test_teams_update_whitelist(monkeypatch):
    reg = _reg()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "")
    c = TestClient(gw.app)
    r = c.post("/api/ui/teams", json={"op": "update", "name": TID,
                                       "cfg": {"ctx_min": 8192, "ctx_pref": 40, "passthrough": True}})
    assert r.status_code == 200, r.text
    t = reg["teams"][TID]
    assert t["ctx_min"] == 8192 and t["ctx_pref"] == 40 and t["passthrough"] is True


def test_teams_update_rejects_non_whitelist(monkeypatch):
    reg = _reg()
    monkeypatch.setattr(gw, "REG", reg)
    c = TestClient(gw.app)
    assert c.post("/api/ui/teams", json={"op": "update", "name": TID,
                                         "cfg": {"kind": "policy"}}).status_code == 400
    assert c.post("/api/ui/teams", json={"op": "update", "name": TID,
                                         "cfg": {"ctx_min": -1}}).status_code == 400
    assert reg["teams"][TID]["kind"] == "gp"  # 非法写不影响原值


def test_teams_update_missing_team_404(monkeypatch):
    monkeypatch.setattr(gw, "REG", _reg())
    assert TestClient(gw.app).post("/api/ui/teams",
                                   json={"op": "update", "name": "ghost", "cfg": {"passthrough": True}}).status_code == 404


# ---- 探活回写健康 ------------------------------------------------------------


def test_teams_probe_writes_health(monkeypatch):
    reg = _reg()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "TEAM_HEALTH", {})
    calls: list[str] = []

    class FakeBackend:
        online = True

        def alive(self):
            return True

    monkeypatch.setattr(gw, "BACKENDS", {M1: FakeBackend(), M2: FakeBackend()})

    async def fake_probe(name: str) -> dict:
        calls.append(name)
        return {"ok": name == M1, "status": 200 if name == M1 else 503}

    monkeypatch.setattr(gw, "_probe_online", fake_probe)
    r = TestClient(gw.app).post("/api/ui/teams", json={"op": "probe", "name": TID})
    assert r.status_code == 200
    body = r.json()
    assert sorted(calls) == [M1, M2]
    assert body["cooling"].get(M2, 0) > 0  # 失败者进冷却
    assert M1 not in body["cooling"]       # 成功者不冷却
    # 冷却中的成员被成员选择跳过
    member, err = gp_scope.translate(reg, f"GP/{TID}", health=gw.TEAM_HEALTH)
    assert err is None and member == M1


def test_teams_probe_unknown_model_cools(monkeypatch):
    reg = _reg()
    reg["teams"][TID]["members"].append({"ref": "model:ghost-m"})
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "TEAM_HEALTH", {})
    monkeypatch.setattr(gw, "BACKENDS", {})
    body = TestClient(gw.app).post("/api/ui/teams", json={"op": "probe", "name": TID}).json()
    assert any(x["model"] == "ghost-m" and not x["ok"] for x in body["results"])
    assert gw.TEAM_HEALTH.get("ghost-m", 0) > 0


# ---- manual 与 GET 视图 ------------------------------------------------------


def test_teams_manual_and_view(monkeypatch):
    reg = _reg()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "_registry_save", lambda: "")
    c = TestClient(gw.app)
    assert c.post("/api/ui/teams", json={"op": "manual", "name": TID}).json()["ok"] is True
    assert reg["teams"][TID].get("manual") is True
    view = c.get("/api/ui/teams").json()
    assert TID in view["teams"] and "cooling" in view and "probe_cache" in view
