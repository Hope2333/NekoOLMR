#!/usr/bin/env python3
"""死模型健康：连续失败 → 从 /v1/models 隐去；成功/TTL/reset 恢复。"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw

MODELS = {
    "m-ok": {"backend": "online", "provider": "p", "ctx": 8192},
    "m-dead": {"backend": "online", "provider": "p", "ctx": 8192},
    "m-default": {"backend": "online", "provider": "p", "ctx": 8192},
}


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(gw, "MODELS", copy.deepcopy(MODELS))
    monkeypatch.setattr(gw, "REG", {"default": "m-default", "models": copy.deepcopy(MODELS),
                                    "providers": {}, "teams": {}})
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "MODEL_HEALTH", {})
    return TestClient(gw.app)


def test_three_failures_hide_model(env):
    for _ in range(3):
        gw._note_model_fail("m-dead", "server")
    assert gw._model_hidden("m-dead") is True
    ids = [m["id"] for m in env.get("/v1/models").json()["data"]]
    assert "m-dead" not in ids
    assert "m-ok" in ids


def test_success_resets_and_unhides(env):
    for _ in range(3):
        gw._note_model_fail("m-dead", "timeout")
    assert gw._model_hidden("m-dead")
    gw._note_model_ok("m-dead")
    assert gw._model_hidden("m-dead") is False
    ids = [m["id"] for m in env.get("/v1/models").json()["data"]]
    assert "m-dead" in ids


def test_rate_limit_does_not_hide(env):
    for _ in range(10):
        gw._note_model_fail("m-ok", "rate_limit")
    assert gw._model_hidden("m-ok") is False


def test_default_never_hidden(env):
    for _ in range(10):
        gw._note_model_fail("m-default", "server")
    assert gw._model_hidden("m-default") is False
    assert "m-default" in [m["id"] for m in env.get("/v1/models").json()["data"]]


def test_ttl_expiry(env, monkeypatch):
    for _ in range(3):
        gw._note_model_fail("m-dead", "server")
    assert gw._model_hidden("m-dead")
    real = gw.time.time
    monkeypatch.setattr(gw.time, "time", lambda: real() + gw.MODEL_HIDE_TTL_S + 5)
    assert gw._model_hidden("m-dead") is False


def test_endpoint_view_and_reset(env):
    for _ in range(3):
        gw._note_model_fail("m-dead", "model_missing")
    view = env.get("/api/ui/model-health").json()
    assert view["hidden"] == ["m-dead"]
    assert view["total"] == 3 and view["visible"] == 2
    assert view["stats"]["m-dead"]["fails"] == 3

    r = env.post("/api/ui/model-health", json={"op": "reset", "model": "m-dead"})
    assert r.status_code == 200 and r.json()["hidden"] == []
    assert env.get("/api/ui/model-health").json()["hidden"] == []

    for _ in range(3):
        gw._note_model_fail("m-dead", "server")
    r = env.post("/api/ui/model-health", json={"op": "reset"})
    assert r.json()["hidden"] == []


def test_endpoint_rejects_unknown_op(env):
    r = env.post("/api/ui/model-health", json={"op": "hide"})
    assert r.status_code == 400
