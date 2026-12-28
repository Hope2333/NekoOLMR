"""sensenova-6.8-flash 下线：从模型清单/提供者移除，作为 sensenova-6.9-flash 的别名。"""
from __future__ import annotations

import json
from pathlib import Path

import gateway.gateway as G
from gateway.registry import load

REAL = Path(__file__).resolve().parent.parent / "gateway" / "registry.json"


def test_68_removed_and_alias_present() -> None:
    r = json.loads(REAL.read_text(encoding="utf-8"))
    assert "sensenova-6.8-flash" not in r["models"]
    prov = r["providers"]["token-sensenova-cn"]["models"]
    assert "sensenova-6.8-flash" not in prov
    for cfg in (r["models"]["sensenova-6.9-flash"], prov["sensenova-6.9-flash"]):
        ids = [a["id"] if isinstance(a, dict) else a for a in cfg.get("aliases", [])]
        assert "sensenova-6.8-flash" in ids
    # 模板上游指向 6.9
    assert r["templates"]["sensenova-flash"]["fields"]["upstream_model"] == "sensenova-6.9-flash"


def test_68_resolves_to_69(monkeypatch) -> None:
    reg = load(REAL)
    models = reg.models()
    assert "sensenova-6.8-flash" not in models
    monkeypatch.setattr(G, "MODELS", models)
    monkeypatch.setattr(G, "ALIASES", {})
    monkeypatch.setattr(G, "REG", {"default": "sensenova-6.9-flash", "teams": {}})
    assert G.resolve("sensenova-6.8-flash") == "sensenova-6.9-flash"
    assert G.resolve("sensenova-6.9-flash") == "sensenova-6.9-flash"
