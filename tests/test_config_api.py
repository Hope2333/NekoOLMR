"""config_api 纯逻辑层测试：schema / handbook / completion / lint。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway import config_api as ca


@pytest.fixture
def client():
    return TestClient(gw.app)


def test_schema_view_shape():
    s = ca.schema_view()
    assert "fields" in s
    assert s["error_classes"] == list(ca.ERROR_CLASSES)
    assert s["action_kinds"] == list(ca.ACTION_KINDS)
    assert "accelerate" in s["presets"]
    assert "retry" in s["fields"] and "children" in s["fields"]["retry"]


def test_handbook_known_and_unknown():
    hb = ca.handbook("retry.hedge.n")
    assert hb["found"] is True
    assert hb["type"] == "int"
    assert "路数" in hb["doc"]
    bad = ca.handbook("retry.no_such_field")
    assert bad["found"] is False


def test_handbook_root_children():
    hb = ca.handbook("retry")
    assert hb["found"] is True
    assert "max" in hb["children"]
    assert "hedge" in hb["children"]


def test_complete_retry_fields():
    r = ca.complete('{\n  "retry": {"ma', len('{\n  "retry": {"ma'))
    labels = {i["label"] for i in r["items"]}
    assert "max" in labels
    assert r["prefix"] == "ma"
    assert all(i["label"].lower().startswith("ma") for i in r["items"])


def test_complete_hedge_children():
    txt = '{"retry": {"hedge": {"ad'
    r = ca.complete(txt, len(txt))
    labels = {i["label"] for i in r["items"]}
    assert "adaptive" in labels


def test_complete_error_classes():
    txt = '{"retry": {"on": {"rate'
    r = ca.complete(txt, len(txt))
    labels = {i["label"] for i in r["items"]}
    assert "rate_limit" in labels


def test_lint_empty_and_syntax():
    assert ca.lint("")["ok"] is False
    bad = ca.lint('{"label": "x",}')  # 尾随逗号
    assert bad["ok"] is False
    assert bad["diagnostics"][0]["severity"] == "error"
    assert bad["diagnostics"][0]["line"] >= 1


def test_lint_valid_spec():
    spec = {
        "label": "测试", "ctx_range": [0, 0],
        "retry": {"max": -1, "on": {"rate_limit": [{"kind": "retry", "wait_ms": 0}]}},
        "limits": {"rpm": 60},
    }
    r = ca.lint(json.dumps(spec, ensure_ascii=False))
    assert r["ok"] is True
    assert r["diagnostics"] == []


def test_lint_unknown_error_class_warns():
    spec = {"retry": {"on": {"bogus_class": [{"kind": "retry"}]}}}
    r = ca.lint(json.dumps(spec))
    assert r["ok"] is True  # warning 不算失败
    assert any(d["severity"] == "warning" for d in r["diagnostics"])


def test_lint_bad_graph():
    spec = {"graph": {"nodes": [{"id": "a", "type": "bogus"}], "edges": []}}
    r = ca.lint(json.dumps(spec))
    assert r["ok"] is False


def test_endpoints_wired(client):
    """四个端点经 gateway 暴露：schema/handbook/complete/lint。"""
    r = client.get("/api/ui/config/schema")
    assert r.status_code == 200
    assert "fields" in r.json()
    hb = client.get("/api/ui/config/handbook?key=retry.max")
    assert hb.status_code == 200 and hb.json()["found"] is True
    cp = client.post("/api/ui/config/complete", json={"text": '{"retry": {"ma', "pos": 16})
    assert cp.status_code == 200 and any(i["label"] == "max" for i in cp.json()["items"])
    ln = client.post("/api/ui/config/lint", json={"text": '{"retry": {}}'})
    assert ln.status_code == 200 and ln.json()["ok"] is True
