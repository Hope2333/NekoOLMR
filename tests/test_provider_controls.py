"""提供者分组 / 启禁用 / 内置标记 + 钥匙视图契约 + 帐号编辑（t936）。

TestClient 注入 tmp registry（monkeypatch gw.REG/MODELS/REG_PATH/BACKENDS），不碰真实数据。
"""
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.registry import load


def _doc() -> dict:
    return {
        "default": "alpha-1",
        "providers": {
            "tok-a": {
                "id": "tok-a",
                "backend": "online",
                "base_url": "https://a.example/v1",
                "key_path": "~/.secrets/a",
                "provider_display_name": "A Label",
                "models": {"alpha-1": {"ctx": 64000}, "alpha-2": {}},
            },
            "token-sensenova-cn": {
                "id": "token-sensenova-cn",
                "backend": "online",
                "base_url": "https://s.example/v1",
                "key_path": "~/.secrets/s",
                "accounts": [
                    {"name": "主", "key_path": "~/.secrets/s"},
                    {"name": "备", "key_path": "~/.secrets/s2"},
                ],
                "models": {"s-1": {}},
            },
            "custom-b": {
                "id": "custom-b",
                "backend": "online",
                "base_url": "https://b.example/v1",
                "key_path": "~/.secrets/b",
                "models": {"beta-1": {}},
            },
        },
        "models": {},
        "image_models": {},
    }


def _install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> types.SimpleNamespace:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(_doc(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reg = load(path)
    mods = reg.models()
    monkeypatch.setattr(gw, "REG", reg)
    monkeypatch.setattr(gw, "MODELS", mods)
    monkeypatch.setattr(gw, "REG_PATH", str(path))
    monkeypatch.setattr(gw, "BACKENDS", {})
    return types.SimpleNamespace(client=TestClient(gw.app), reg=reg, path=path)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    return _install(monkeypatch, tmp_path)


def _disk(rig) -> dict:
    return json.loads(rig.path.read_text(encoding="utf-8"))


def _post(rig, op: str, **kw):
    return rig.client.post("/api/ui/providers", json={"op": op, **kw})


def _keys_post(rig, body: dict):
    return rig.client.post("/api/ui/keys", json=body)


# ------------------------------------------------------------------ groups


def test_groups_crud_and_remove_clears_provider_group(rig):
    r = _post(rig, "add-group", name="国内")
    assert r.status_code == 200, r.text
    g1 = r.json()["group"]
    assert g1["name"] == "国内" and g1["id"]
    r2 = _post(rig, "add-group", name="海外")
    assert r2.status_code == 200
    g2 = r2.json()["group"]
    assert g2["id"] != g1["id"]

    view = rig.client.get("/api/ui/providers").json()
    assert view["groups"] == [g1, g2]

    r = _post(rig, "rename-group", id=g1["id"], name="国内主力")
    assert r.status_code == 200, r.text
    view = rig.client.get("/api/ui/providers").json()
    assert view["groups"][0] == {"id": g1["id"], "name": "国内主力"}

    r = _post(rig, "set-group", name="tok-a", group=g1["id"])
    assert r.status_code == 200, r.text
    assert rig.client.get("/api/ui/providers").json()["providers"]["tok-a"]["provider_group"] == g1["id"]
    assert _disk(rig)["providers"]["tok-a"]["provider_group"] == g1["id"]

    r = _post(rig, "remove-group", id=g1["id"])
    assert r.status_code == 200, r.text
    disk = _disk(rig)
    assert disk["providers"]["tok-a"]["provider_group"] == ""
    assert [g["id"] for g in disk["provider_groups"]] == [g2["id"]]
    assert [g["id"] for g in rig.client.get("/api/ui/providers").json()["groups"]] == [g2["id"]]


def test_set_group_invalid_returns_400(rig):
    r = _post(rig, "set-group", name="tok-a", group="no-such-group")
    assert r.status_code == 400
    assert "provider_group" in r.json()["error"]
    assert rig.client.get("/api/ui/providers").json()["providers"]["tok-a"]["provider_group"] == ""


# --------------------------------------------------------------- set-enabled


def test_set_enabled_toggles_models_and_routes(rig):
    assert "alpha-1" in gw.MODELS
    ids = {m["id"] for m in rig.client.get("/v1/models").json()["data"]}
    assert "alpha-1" in ids

    r = _post(rig, "set-enabled", name="tok-a", enabled=False)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["enabled"] is False and body["name"] == "tok-a"
    assert "alpha-1" not in gw.MODELS and "alpha-2" not in gw.MODELS
    assert "alpha-1" not in gw.BACKENDS
    ids = {m["id"] for m in rig.client.get("/v1/models").json()["data"]}
    assert "alpha-1" not in ids and "alpha-2" not in ids
    assert _disk(rig)["providers"]["tok-a"]["enabled"] is False
    assert rig.client.get("/api/ui/providers").json()["providers"]["tok-a"]["enabled"] is False

    # 被禁用提供者的模型走 chat → 明确 404（不是 500）
    r = rig.client.post("/v1/chat/completions", json={
        "model": "alpha-1", "messages": [{"role": "user", "content": "hi"}],
    })
    assert r.status_code in (404, 503)
    assert r.status_code == 404

    r = _post(rig, "set-enabled", name="tok-a", enabled=True)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    assert "alpha-1" in gw.MODELS and "alpha-2" in gw.MODELS
    assert "alpha-1" in gw.BACKENDS and "alpha-2" in gw.BACKENDS
    ids = {m["id"] for m in rig.client.get("/v1/models").json()["data"]}
    assert "alpha-1" in ids and "alpha-2" in ids
    assert _disk(rig)["providers"]["tok-a"]["enabled"] is True


def test_set_enabled_invalid_payload(rig):
    assert _post(rig, "set-enabled", name="tok-a", enabled="false").status_code == 400
    assert _post(rig, "set-enabled", name="nope", enabled=False).status_code == 404


# ------------------------------------------------------------ builtin remove


def test_builtin_provider_remove_409_custom_ok(rig):
    r = _post(rig, "remove", name="token-sensenova-cn", cascade=True)
    assert r.status_code == 409
    assert r.json()["error"] == "内置提供者不可删除（可禁用）"
    assert "token-sensenova-cn" in _disk(rig)["providers"]

    r = _post(rig, "remove", name="custom-b", cascade=True)
    assert r.status_code == 200, r.text
    assert "custom-b" not in _disk(rig)["providers"]
    view = rig.client.get("/api/ui/providers").json()
    assert "custom-b" not in view["providers"]
    assert "beta-1" not in gw.MODELS


def test_provider_view_builtin_enabled_group_defaults(rig):
    view = rig.client.get("/api/ui/providers").json()
    assert view["groups"] == []
    assert view["count"] == 3
    for pid, pv in view["providers"].items():
        assert pv["builtin"] is (pid == "token-sensenova-cn")
        assert pv["enabled"] is True
        assert pv["provider_group"] == ""


# ----------------------------------------------------------------- keys view


def test_keys_view_object_providers_and_row_fields(rig):
    r = rig.client.get("/api/ui/keys")
    assert r.status_code == 200
    body = r.json()
    assert body["groups"] == []
    ids = [p["id"] for p in body["providers"]]
    assert ids == sorted(ids) == ["custom-b", "tok-a", "token-sensenova-cn"]
    by_id = {p["id"]: p for p in body["providers"]}
    assert by_id["tok-a"] == {
        "id": "tok-a", "label": "A Label", "group": "", "enabled": True, "builtin": False,
    }
    assert by_id["token-sensenova-cn"]["builtin"] is True
    assert by_id["token-sensenova-cn"]["label"] == "token-sensenova-cn"
    assert by_id["custom-b"]["builtin"] is False

    for row in body["keys"]:
        assert {"provider_label", "provider_group", "provider_enabled", "provider_builtin"} <= set(row)
    s_rows = [k for k in body["keys"] if k["provider"] == "token-sensenova-cn"]
    assert [(k["account"], k["provider_label"], k["provider_builtin"]) for k in s_rows] == [
        ("主", "token-sensenova-cn", True),
        ("备", "token-sensenova-cn", True),
    ]

    _post(rig, "add-group", name="G")
    gid = rig.client.get("/api/ui/providers").json()["groups"][0]["id"]
    _post(rig, "set-group", name="tok-a", group=gid)
    _post(rig, "set-enabled", name="tok-a", enabled=False)
    body = rig.client.get("/api/ui/keys").json()
    assert body["groups"] == [{"id": gid, "name": "G"}]
    by_id = {p["id"]: p for p in body["providers"]}
    assert by_id["tok-a"]["group"] == gid and by_id["tok-a"]["enabled"] is False
    a_row = [k for k in body["keys"] if k["provider"] == "tok-a"][0]
    assert a_row["provider_group"] == gid and a_row["provider_enabled"] is False


# ------------------------------------------------------------ update-account


def test_update_account_rename_and_key_path(rig):
    r = _keys_post(rig, {"op": "update-account", "provider": "token-sensenova-cn",
                         "name": "备", "new_name": "备用", "key_path": "~/.secrets/s3"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert isinstance(body["providers"], list)
    row = [k for k in body["keys"] if k["provider"] == "token-sensenova-cn" and k["account"] == "备用"]
    assert row and row[0]["key_path"] == "~/.secrets/s3"
    accs = _disk(rig)["providers"]["token-sensenova-cn"]["accounts"]
    assert {"name": "备用", "key_path": "~/.secrets/s3"} in accs
    assert not any(a.get("name") == "备" for a in accs)


def test_update_account_duplicate_name_409_and_bad_path_400(rig):
    r = _keys_post(rig, {"op": "update-account", "provider": "token-sensenova-cn",
                         "name": "备", "new_name": "主"})
    assert r.status_code == 409
    r = _keys_post(rig, {"op": "update-account", "provider": "token-sensenova-cn",
                         "name": "备", "new_name": "新名", "key_path": "/etc/passwd"})
    assert r.status_code == 400
    # 校验失败的 400 不得留下改名残留
    accs = _disk(rig)["providers"]["token-sensenova-cn"]["accounts"]
    assert [a["name"] for a in accs] == ["主", "备"]
    assert _keys_post(rig, {"op": "update-account", "provider": "tok-a",
                            "name": "不存在", "new_name": "x"}).status_code == 404


def test_update_account_materializes_implicit_account(rig):
    r = _keys_post(rig, {"op": "update-account", "provider": "custom-b",
                         "name": "主", "new_name": "默认"})
    assert r.status_code == 200, r.text
    accs = _disk(rig)["providers"]["custom-b"]["accounts"]
    assert accs == [{"name": "默认", "key_path": "~/.secrets/b"}]
