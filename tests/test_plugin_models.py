"""插件反代模型侧载（overview 快照层，不写 REG/MODELS）。"""

import gateway.gateway as gw


def test_plugin_models_side_loaded(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: pid == "nekorouter")
    monkeypatch.setattr(
        gw._nr,
        "_STATS",
        {"models_cache": [{"id": "zen-a", "name": "Zen A", "ctx": 32000, "free": True}]},
    )
    monkeypatch.setattr(
        gw,
        "_reg_data",
        lambda: {"plugins": {"nekorouter": {"config": {"upstream_base": "https://opencode.ai/zen/v1"}}}},
    )
    out = gw._plugin_model_entries()
    assert len(out) == 1
    row = out[0]
    assert row["id"] == "zen-a" and row["plugin"] == "nekorouter"
    assert row["context_length"] == 32000
    assert row["cfg"]["host"] == "opencode.ai"
    assert row["provider_label"] == "NekoRouter · OpenCode Free"
    assert row["plugin_name"] == "NekoRouter"
    assert row["free"] is True


def test_plugin_models_disabled(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: False)
    assert gw._plugin_model_entries() == []


def test_plugin_models_skip_collision(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: pid == "nekorouter")
    first = next(iter(gw.MODELS))
    monkeypatch.setattr(gw._nr, "_STATS", {"models_cache": [{"id": first, "ctx": 1}]})
    monkeypatch.setattr(gw, "_reg_data", lambda: {"plugins": {"nekorouter": {"config": {}}}})
    assert gw._plugin_model_entries() == []


def test_plugin_models_free_only_default(monkeypatch):
    """默认只侧载免费档位（*-free / big-pickle）。"""
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: pid == "nekorouter")
    monkeypatch.setattr(
        gw._nr,
        "_STATS",
        {"models_cache": [
            {"id": "free-a", "ctx": 1000, "free": True},
            {"id": "claude-sonnet-9", "ctx": 2000, "free": False},
            {"id": "big-pickle", "ctx": 3000, "free": True},
        ]},
    )
    monkeypatch.setattr(gw, "_reg_data", lambda: {"plugins": {"nekorouter": {"config": {}}}})
    ids = [r["id"] for r in gw._plugin_model_entries()]
    assert ids == ["free-a", "big-pickle"]


def test_plugin_models_free_only_off(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: pid == "nekorouter")
    monkeypatch.setattr(gw._nr, "_STATS", {"models_cache": [{"id": "claude-sonnet-9", "ctx": 2000, "free": False}]})
    monkeypatch.setattr(
        gw,
        "_reg_data",
        lambda: {"plugins": {"nekorouter": {"config": {"free_only": False}}}},
    )
    assert [r["id"] for r in gw._plugin_model_entries()] == ["claude-sonnet-9"]


def test_zen_proxy_rejects_paid_model(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(gw, "_plugin_on", lambda pid: True)
    monkeypatch.setattr(gw, "_reg_data", lambda: {"plugins": {"nekorouter": {"config": {}}}})
    with TestClient(gw.app) as c:
        r = c.post("/zen/v1/chat/completions", json={"model": "claude-sonnet-9", "messages": []})
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "neko.paid_model_denied"
