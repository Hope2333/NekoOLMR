#!/usr/bin/env python3
"""蓝图节点图编译器：结构校验、语义编译、与预设等价、端点集成。"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import bluegraph as bg


@pytest.fixture()
def tmp_registry_client(monkeypatch, tmp_path):
    from gateway.registry import Registry

    data = {"default": "m1", "models": {"m1": {"backend": "online", "ctx": 8192}},
            "providers": {}, "teams": {}, "blueprints": {}}
    reg = Registry(tmp_path / "registry.json", data)
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", reg.models())
    monkeypatch.setattr(gw, "BACKENDS", {})
    monkeypatch.setattr(gw, "_registry_save", lambda: "backup-test")
    return TestClient(gw.app), reg


def _graph(nodes, edges):
    return {"nodes": nodes, "edges": edges}


def _trig(classes=None, nid="t1"):
    return {"id": nid, "type": "trigger", "x": 0, "y": 0, "props": {"classes": classes or []}}


def _act(kind, nid="a1", **props):
    return {"id": nid, "type": "action", "x": 0, "y": 0, "props": dict({"kind": kind}, **props)}


def test_compile_chain_maps_classes():
    g = _graph([_trig(["rate_limit", "server"]), _act("retry", wait_ms=0, max=-1)], [{"from": "t1:out", "to": "a1:in"}])
    spec, err = bg.compile_graph(g)
    assert err == ""
    assert set(spec["retry"]["on"]) == {"rate_limit", "server"}
    assert spec["retry"]["on"]["rate_limit"] == [{"kind": "retry", "wait_ms": 0, "max": -1}]
    assert spec["retry"]["max"] == -1


def test_hedge_budget_limits_modifiers():
    g = _graph(
        [
            _trig(),
            _act("retry", wait_ms=0, max=-1),
            {"id": "h1", "type": "hedge", "x": 0, "y": 0, "props": {"n": 3, "delay_ms": 120, "adaptive": True}},
            {"id": "b1", "type": "budget", "x": 0, "y": 0, "props": {"max_wall_s": 45, "max_waves": 8}},
            {"id": "l1", "type": "limits", "x": 0, "y": 0, "props": {"rpm": 60, "concurrency": 2}},
        ],
        [{"from": "t1:out", "to": "a1:in"}],
    )
    spec, err = bg.compile_graph(g)
    assert err == ""
    assert spec["retry"]["hedge"]["n"] == 3 and spec["retry"]["hedge"]["adaptive"] is True
    assert spec["retry"]["budget"] == {"max_wall_s": 45, "max_waves": 8, "max_parallel": 0}
    assert spec["limits"] == {"rpm": 60, "concurrency": 2}


def test_condition_skips_but_chain_continues():
    g = _graph(
        [
            _trig(["rate_limit"]),
            {"id": "c1", "type": "condition", "x": 0, "y": 0, "props": {"class": "server"}},
            _act("stop"),
        ],
        [{"from": "t1:out", "to": "c1:in"}, {"from": "c1:out", "to": "a1:in"}],
    )
    spec, err = bg.compile_graph(g)
    assert err == ""
    assert spec["retry"]["on"]["rate_limit"] == [{"kind": "stop"}]


def test_validation_errors():
    cases = [
        ({"nodes": [], "edges": []}, "非空"),
        (_graph([{"id": "x", "type": "nope", "props": {}}], []), "类型非法"),
        (_graph([_trig(), _act("retry")], [{"from": "t1:out", "to": "zz:in"}]), "不存在的节点"),
        (_graph([_trig(), _act("retry")], [{"from": "t1:out", "to": "t1:in"}]), "自连"),
        (_graph([_act("retry")], []), "trigger"),
        (_graph([_trig(), _act("explode")], [{"from": "t1:out", "to": "a1:in"}]), "kind 非法"),
        (_graph([_trig(["nope"]), _act("retry")], [{"from": "t1:out", "to": "a1:in"}]), "未知错误类"),
    ]
    for g, needle in cases:
        spec, err = bg.compile_graph(g)
        assert spec is None and needle in err, (g, err)


def test_cycle_rejected():
    g = _graph(
        [_trig(), _act("retry", nid="a1"), _act("retry", nid="a2")],
        [{"from": "t1:out", "to": "a1:in"}, {"from": "a1:out", "to": "a2:in"}, {"from": "a2:out", "to": "a1:in"}],
    )
    spec, err = bg.compile_graph(g)
    assert spec is None and "环" in err


def test_preset_graphs_compile():
    for kind in ("instant", "accelerate", "hedged", "backoff", "cost-saver", "strict", "off"):
        spec, err = bg.compile_graph(bg.preset_graph(kind))
        assert err == "", kind
        assert spec["retry"]["on"], kind


def test_accelerate_preset_shape():
    spec, _ = bg.compile_graph(bg.preset_graph("accelerate"))
    assert spec["retry"]["max"] == -1
    assert spec["retry"]["ignore_retry_after"] is True
    hedge = spec["retry"]["hedge"]
    assert hedge["n"] == 4 and hedge["delay_ms"] == 320 and hedge["max_parallel"] == 4
    assert spec["retry"]["budget"] == {"max_wall_s": 120, "max_waves": 120, "max_parallel": 4}


def test_endpoint_accepts_graph(tmp_registry_client):
    client, reg = tmp_registry_client
    spec = {
        "id": "graph-bp",
        "label": "图蓝图",
        "graph": bg.preset_graph("hedged"),
    }
    r = client.post("/api/ui/blueprints", json={"op": "save", "name": "图蓝图", "id": "graph-bp", "spec": spec})
    assert r.status_code == 200, r.text
    view = client.get("/api/ui/blueprints").json()
    row = next(b for b in view["blueprints"] if b["id"] == "graph-bp")
    assert row["graph"]["nodes"] and row["retry"]["hedge"]["n"] == 2


def test_endpoint_rejects_bad_graph(tmp_registry_client):
    client, reg = tmp_registry_client
    r = client.post(
        "/api/ui/blueprints",
        json={"op": "save", "name": "坏图", "id": "bad",
              "spec": {"id": "bad", "graph": {"nodes": [{"id": "t1", "type": "trigger"}], "edges": []}}},
    )
    assert r.status_code == 400
    assert "graph" in r.json()["error"]
