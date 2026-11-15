"""t5：/api/ui/providers CRUD + 旧 /api/ui/registry 模型 op 兼容映射。

TestClient 注入 temp registry（monkeypatch gw.REG/MODELS/REG_PATH/BACKENDS），
不碰真实 registry.json；所有断言读回写盘后的 JSON，验证最终结构。
"""
from __future__ import annotations

import copy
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
            "tok-b": {
                "id": "tok-b",
                "backend": "online",
                "base_url": "https://b.example/v1",
                "key_path": "~/.secrets/b",
                "models": {"beta-1": {}},
            },
        },
        "models": {},
        "image_models": {
            "img-1": {"backend": "online", "base_url": "https://img.example/v1"},
        },
    }


def _v1_doc() -> dict:
    return {
        "default": "local-a",
        "models": {
            "local-a": {"backend": "llama", "model_path": "/tmp/a.gguf", "ctx": 4096},
            "web-1": {
                "backend": "online",
                "base_url": "https://w.example/v1",
                "key_path": "~/.secrets/w",
            },
        },
    }


def _install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, doc: dict,
             tag: str) -> types.SimpleNamespace:
    path = tmp_path / f"registry-{tag}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reg = load(path)
    reg.models()  # v2：从 providers 派生镜像
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", reg.models())
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "BACKENDS", {})
    return types.SimpleNamespace(client=TestClient(gw.app), reg=reg, path=path, tag=tag)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    return _install(monkeypatch, tmp_path, _v2_doc(), "v2")


def _disk(rig: types.SimpleNamespace) -> dict:
    return json.loads(rig.path.read_text(encoding="utf-8"))


def _providers(rig: types.SimpleNamespace) -> dict:
    return _disk(rig)["providers"]


def _baks(rig: types.SimpleNamespace) -> list[Path]:
    return sorted(rig.path.parent.glob(f"{rig.path.name}.bak-*"))


def _post(rig, op: str, **kw) -> object:
    return rig.client.post("/api/ui/providers", json={"op": op, **kw})


# ---------------------------------------------------------------- provider GET


def test_get_providers_view(rig):
    r = rig.client.get("/api/ui/providers")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 2
    a = body["providers"]["tok-a"]
    assert a["id"] == "tok-a"
    assert a["base_url"] == "https://a.example/v1"
    assert a["retry"] == {"attempts": 2}
    assert set(a["models"]) == {"alpha-1", "alpha-2"}
    assert a["models"]["alpha-1"]["overrides"] == ["ctx"]
    assert a["models"]["alpha-1"]["ctx"] == 64000
    assert a["models"]["alpha-2"]["overrides"] == []
    assert a["health"] is None  # METRICS 无数据 → null，不发明存储


def test_old_registry_view_still_serializes(rig):
    r = rig.client.get("/api/ui/registry")
    assert r.status_code == 200
    body = r.json()
    assert body["registry"]["default"] == "alpha-1"
    assert len(body["registry"]["models"]) == 3
    assert body["registry"]["providers"]["tok-a"]["id"] == "tok-a"


# ------------------------------------------------------- model ops via providers


def test_add_model_matches_provider_triple(rig):
    n = len(_baks(rig))
    r = _post(rig, "add-model", name="alpha-3", cfg={
        "backend": "online", "base_url": "https://a.example/v1",
        "key_path": "~/.secrets/a", "ctx": 8000,
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert set(providers["tok-a"]["models"]) == {"alpha-1", "alpha-2", "alpha-3"}
    assert providers["tok-a"]["models"]["alpha-3"] == {"ctx": 8000}
    assert len(providers) == 2
    assert gw.MODELS["alpha-3"]["ctx"] == 8000
    assert len(_baks(rig)) == n + 1


def test_add_model_new_triple_creates_adhoc(rig):
    r = _post(rig, "add-model", name="gamma-1", cfg={
        "backend": "online", "base_url": "https://c.example/v1",
        "key_path": "~/.secrets/c",
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert "adhoc-1" in providers
    assert providers["adhoc-1"]["base_url"] == "https://c.example/v1"
    assert set(providers["adhoc-1"]["models"]) == {"gamma-1"}
    assert providers["adhoc-1"]["models"]["gamma-1"] == {}
    # 第二个不同三元组 → adhoc-2
    r2 = _post(rig, "add-model", name="gamma-2", cfg={
        "backend": "online", "base_url": "https://d.example/v1",
        "key_path": "~/.secrets/d",
    })
    assert r2.status_code == 200, r2.text
    assert "adhoc-2" in _providers(rig)


def test_add_model_duplicate_409_and_missing_update_404(rig):
    cfg = {"backend": "online", "base_url": "https://a.example/v1",
           "key_path": "~/.secrets/a"}
    assert _post(rig, "add-model", name="alpha-1", cfg=cfg).status_code == 409
    assert _post(rig, "update-model", name="nope", cfg=cfg).status_code == 404
    assert _post(rig, "remove-model", name="nope").status_code == 404


def test_update_model_rewrites_diff_and_moves_provider(rig):
    r = _post(rig, "update-model", name="alpha-2", cfg={
        "backend": "online", "base_url": "https://a.example/v1",
        "key_path": "~/.secrets/a", "ctx": 32000,
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert providers["tok-a"]["models"]["alpha-2"] == {"ctx": 32000}
    # 换三元组 = FROZEN 变更 → 400 拒绝（t4 计划语义：模型不可覆盖 base_url/key_path，
    # 合法路径是父级 provider update / 新建模型）。原 t5 上移语义已废（evil proxy 事故）。
    r2 = _post(rig, "update-model", name="alpha-2", cfg={
        "backend": "online", "base_url": "https://b.example/v1",
        "key_path": "~/.secrets/b", "ctx": 12000,
    })
    assert r2.status_code == 400, r2.text
    assert "FROZEN" in r2.json()["error"]
    providers = _providers(rig)
    assert providers["tok-a"]["models"]["alpha-2"] == {"ctx": 32000}  # 未动
    assert "alpha-2" not in providers["tok-b"]["models"]
    assert gw.MODELS["alpha-2"]["base_url"] == "https://a.example/v1"


def test_remove_model_and_default_guard(rig):
    n_models = len(rig.reg.models())
    assert _post(rig, "remove-model", name="alpha-1").status_code == 409  # 默认模型
    r = _post(rig, "remove-model", name="alpha-2")
    assert r.status_code == 200, r.text
    assert "alpha-2" not in _providers(rig)["tok-a"]["models"]
    assert len(rig.reg.models()) == n_models - 1
    assert "alpha-2" not in gw.MODELS
    # 删掉唯一子模型 → provider 被剪
    r2 = _post(rig, "remove-model", name="beta-1")
    assert r2.status_code == 200, r2.text
    assert "tok-b" not in _providers(rig)


# ------------------------------------------------------------- provider CRUD


def test_provider_add_update_remove_flow(rig):
    r = _post(rig, "add", name="tok-d", cfg={
        "backend": "online", "base_url": "https://d.example/v1",
        "key_path": "~/.secrets/d", "models": {"delta-1": {"ctx": 1000}},
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert providers["tok-d"]["models"] == {"delta-1": {"ctx": 1000}}
    assert gw.MODELS["delta-1"]["base_url"] == "https://d.example/v1"

    r = _post(rig, "update", name="tok-d", cfg={
        "backend": "online", "base_url": "https://d2.example/v1",
        "key_path": "~/.secrets/d",
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert providers["tok-d"]["base_url"] == "https://d2.example/v1"
    assert providers["tok-d"]["models"] == {"delta-1": {"ctx": 1000}}
    assert gw.MODELS["delta-1"]["base_url"] == "https://d2.example/v1"

    assert _post(rig, "add", name="tok-d", cfg={}).status_code == 409
    assert _post(rig, "remove", name="ghost").status_code == 404

    before = len(rig.reg.models())
    assert _post(rig, "remove", name="tok-d").status_code == 409  # 有子模型
    r = _post(rig, "remove", name="tok-d", cascade=True)
    assert r.status_code == 200, r.text
    assert "tok-d" not in _providers(rig)
    assert "delta-1" not in gw.MODELS
    assert len(rig.reg.models()) == before - 1


def test_provider_remove_empty_is_ok(rig):
    _post(rig, "add", name="empty-p", cfg={"backend": "online",
                                            "base_url": "https://e.example/v1"})
    # save 会剪空 provider（t2 语义）
    assert "empty-p" not in _providers(rig)


# ------------------------------------------------------------ restore-inherit


def test_restore_inherit_removes_override_and_rebuilds_mirror(rig):
    r = _post(rig, "restore-inherit", model="alpha-1", fields=["ctx"])
    assert r.status_code == 200, r.text
    assert r.json()["removed"] == ["ctx"]
    assert _providers(rig)["tok-a"]["models"]["alpha-1"] == {}
    assert gw.MODELS["alpha-1"].get("ctx") is None
    assert _post(rig, "restore-inherit", model="nope").status_code == 404


# ------------------------------------------------------- old op compatibility


_OPS = [
    ("add-model", "new-1", {"backend": "online", "base_url": "https://a.example/v1",
                            "key_path": "~/.secrets/a", "ctx": 2048}),
    ("add-model", "gamma-9", {"backend": "online", "base_url": "https://z.example/v1",
                              "key_path": "~/.secrets/z"}),
    ("update-model", "alpha-2", {"backend": "online", "base_url": "https://a.example/v1",
                                 "key_path": "~/.secrets/a", "ctx": 4096}),
    ("remove-model", "alpha-2", None),
]


def test_old_and_new_model_ops_same_final_providers(rig, monkeypatch, tmp_path):
    for op, name, cfg in _OPS:
        body = {"op": op, "name": name}
        if cfg is not None:
            body["cfg"] = cfg
        r = rig.client.post("/api/ui/registry", json=body)
        assert r.status_code == 200, (op, r.text)
    old_state = _providers(rig)

    rig2 = _install(monkeypatch, tmp_path, _v2_doc(), "v2-new")
    for op, name, cfg in _OPS:
        body = {"op": op, "name": name}
        if cfg is not None:
            body["cfg"] = cfg
        r = rig2.client.post("/api/ui/providers", json=body)
        assert r.status_code == 200, (op, r.text)
    assert _providers(rig2) == old_state


def test_image_model_op_stays_top_level(rig):
    r = rig.client.post("/api/ui/registry", json={
        "op": "add-image-model", "name": "img-2",
        "cfg": {"backend": "online", "base_url": "https://img2.example/v1"},
    })
    assert r.status_code == 200, r.text
    doc = _disk(rig)
    assert "img-2" in doc["image_models"]
    assert all("img-2" not in (p.get("models") or {}) for p in doc["providers"].values())


# --------------------------------------------------------------- backups/alias


def test_each_write_backs_up_once(rig):
    before = len(_baks(rig))
    cfg_ok = {"backend": "online", "base_url": "https://a.example/v1",
              "key_path": "~/.secrets/a"}
    assert _post(rig, "add-model", name="bk-1", cfg=cfg_ok).status_code == 200
    assert _post(rig, "update-model", name="bk-1", cfg={**cfg_ok, "ctx": 111}).status_code == 200
    assert _post(rig, "remove-model", name="bk-1").status_code == 200
    assert len(_baks(rig)) == before + 3


def test_save_keeps_live_models_alias(rig):
    assert gw.MODELS is rig.reg.data["models"]
    _post(rig, "add-model", name="alias-1", cfg={
        "backend": "online", "base_url": "https://a.example/v1",
        "key_path": "~/.secrets/a",
    })
    assert gw.MODELS is rig.reg.data["models"]
    assert "alias-1" in gw.MODELS


# -------------------------------------------------------------------- v1 mode


def test_v1_registry_supports_same_ops(monkeypatch, tmp_path):
    rig = _install(monkeypatch, tmp_path, _v1_doc(), "v1")
    r = rig.client.get("/api/ui/providers")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1  # 本地模型不进 providers
    assert body["providers"]["w-example"]["base_url"] == "https://w.example/v1"
    assert set(body["providers"]) == {"w-example"}

    r = _post(rig, "add-model", name="web-2", cfg={
        "backend": "online", "base_url": "https://w.example/v1",
        "key_path": "~/.secrets/w",
    })
    assert r.status_code == 200, r.text
    providers = _providers(rig)
    assert set(providers["w-example"]["models"]) == {"web-1", "web-2"}
    assert "local-a" in gw.MODELS  # 本地模型仍在顶层 models
    assert gw.MODELS is rig.reg.data["models"]

    r = _post(rig, "remove-model", name="web-2")
    assert r.status_code == 200, r.text
    assert set(_providers(rig)["w-example"]["models"]) == {"web-1"}
