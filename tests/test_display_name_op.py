"""主显示名（display_name）经 update-model / /api/ui/registry 设置、清除、校验与 /v1/models 绑定。"""
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.registry import load


def _v2_doc() -> dict:
    return {
        "default": "alpha-1",
        "tool_mode": "inject",
        "providers": {
            "tok-a": {
                "id": "tok-a",
                "backend": "online",
                "base_url": "https://a.example/v1",
                "key_path": "~/.secrets/a",
                "retry": {"attempts": 2},
                "models": {"alpha-1": {"ctx": 64000}, "alpha-2": {}},
            },
        },
        "models": {},
        "image_models": {},
    }


def _install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, doc: dict,
             tag: str) -> types.SimpleNamespace:
    path = tmp_path / f"registry-{tag}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reg = load(path)
    reg.models()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", reg.models())
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "BACKENDS", {})
    return types.SimpleNamespace(client=TestClient(gw.app), reg=reg, path=path, tag=tag)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    return _install(monkeypatch, tmp_path, _v2_doc(), "dn")


def _providers_view(rig: types.SimpleNamespace) -> dict:
    r = rig.client.get("/api/ui/providers")
    assert r.status_code == 200, r.text
    return r.json()["providers"]


def _child_cfg(rig: types.SimpleNamespace, pid: str, name: str) -> dict:
    view = _providers_view(rig)
    cfg = dict(view[pid]["models"][name])
    cfg.pop("overrides", None)
    return cfg


def _models_card(rig: types.SimpleNamespace, mid: str) -> dict:
    r = rig.client.get("/v1/models")
    assert r.status_code == 200, r.text
    for m in r.json()["data"]:
        if m["id"] == mid:
            return m
    raise AssertionError(f"{mid} not in /v1/models")


def test_display_name_set_roundtrip_and_v1_models_name(rig):
    cfg = {**_child_cfg(rig, "tok-a", "alpha-1"), "display_name": "阿尔法一号"}
    r = rig.client.post("/api/ui/providers", json={"op": "update-model", "name": "alpha-1", "cfg": cfg})
    assert r.status_code == 200, r.text

    view = _providers_view(rig)["tok-a"]["models"]["alpha-1"]
    assert view["display_name"] == "阿尔法一号"
    assert "display_name" in view["overrides"]
    assert _models_card(rig, "alpha-1")["name"] == "阿尔法一号"
    # 落盘：provider 子条目保存（顶层镜像可重新派生）
    disk = json.loads(rig.path.read_text(encoding="utf-8"))
    assert disk["providers"]["tok-a"]["models"]["alpha-1"]["display_name"] == "阿尔法一号"


def test_display_name_clear_falls_back_to_id(rig):
    cfg = {**_child_cfg(rig, "tok-a", "alpha-2"), "display_name": "临时名"}
    r = rig.client.post("/api/ui/providers", json={"op": "update-model", "name": "alpha-2", "cfg": cfg})
    assert r.status_code == 200, r.text
    assert _models_card(rig, "alpha-2")["name"] == "临时名"

    cfg2 = _child_cfg(rig, "tok-a", "alpha-2")
    cfg2.pop("display_name", None)
    r = rig.client.post("/api/ui/providers", json={"op": "update-model", "name": "alpha-2", "cfg": cfg2})
    assert r.status_code == 200, r.text
    view = _providers_view(rig)["tok-a"]["models"]["alpha-2"]
    assert "display_name" not in view
    assert "display_name" not in (view.get("overrides") or [])
    assert _models_card(rig, "alpha-2")["name"] == "alpha-2"


def test_display_name_via_registry_endpoint(rig):
    cfg = {**_child_cfg(rig, "tok-a", "alpha-1"), "display_name": "注册表入口名"}
    r = rig.client.post("/api/ui/registry", json={"op": "update-model", "name": "alpha-1", "cfg": cfg})
    assert r.status_code == 200, r.text
    assert _providers_view(rig)["tok-a"]["models"]["alpha-1"]["display_name"] == "注册表入口名"
    assert _models_card(rig, "alpha-1")["name"] == "注册表入口名"


def test_overview_cache_invalidated_on_registry_write(rig):
    """保存主显示名后总览短 TTL 缓存须立即失效（同一 TTL 窗口内即可见新名）。"""
    gw._OVERVIEW_CACHE.update(ts=-1e9, key=None, value=None)
    try:
        def overview_name(mid: str) -> str:
            r = rig.client.get("/api/ui/overview")
            assert r.status_code == 200, r.text
            for m in r.json()["models"]:
                if m["id"] == mid:
                    return m["name"]
            raise AssertionError(f"{mid} not in overview models")

        assert overview_name("alpha-1") == "alpha-1"  # 预热缓存
        cfg = {**_child_cfg(rig, "tok-a", "alpha-1"), "display_name": "新鲜名"}
        r = rig.client.post("/api/ui/registry", json={"op": "update-model", "name": "alpha-1", "cfg": cfg})
        assert r.status_code == 200, r.text
        assert overview_name("alpha-1") == "新鲜名"
    finally:
        gw._OVERVIEW_CACHE.update(ts=-1e9, key=None, value=None)


@pytest.mark.parametrize("bad", [123, ["x"], {"a": 1}, "x" * 201])
def test_display_name_invalid_rejected(rig, bad):
    cfg = {**_child_cfg(rig, "tok-a", "alpha-1"), "display_name": bad}
    r = rig.client.post("/api/ui/providers", json={"op": "update-model", "name": "alpha-1", "cfg": cfg})
    assert r.status_code == 400, r.text
    assert "display_name" in r.text
