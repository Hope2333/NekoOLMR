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
        lambda: {"plugins": {"configs": {"nekorouter": {"base_url": "https://opencode.ai/zen/v1"}}}},
    )
    out = gw._plugin_model_entries()
    assert len(out) == 1
    row = out[0]
    assert row["id"] == "zen-a" and row["plugin"] == "nekorouter"
    assert row["context_length"] == 32000
    assert row["cfg"]["host"] == "opencode.ai"
    assert row["free"] is True


def test_plugin_models_disabled(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: False)
    assert gw._plugin_model_entries() == []


def test_plugin_models_skip_collision(monkeypatch):
    monkeypatch.setattr(gw._plugins, "is_enabled", lambda data, pid: pid == "nekorouter")
    first = next(iter(gw.MODELS))
    monkeypatch.setattr(gw._nr, "_STATS", {"models_cache": [{"id": first, "ctx": 1}]})
    monkeypatch.setattr(gw, "_reg_data", lambda: {"plugins": {"configs": {}}})
    assert gw._plugin_model_entries() == []
