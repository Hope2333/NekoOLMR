"""组管理回归：rename-group / clone-group（tmp registry 隔离，不污染真实库）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402
from gateway.registry import Registry  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402


def _reg(tmp_path):
    p = tmp_path / "registry.json"
    data = {
        "models": {
            "m1": {"backend": "online", "base_url": "https://x/v1", "key_path": "~/.secrets/a", "group": "主力"},
            "m2": {"backend": "online", "base_url": "https://x/v1", "key_path": "~/.secrets/a", "group": "主力"},
            "m3": {"backend": "online", "base_url": "https://y/v1", "key_path": "~/.secrets/b", "group": "备用"},
        },
        "teams": {
            "主力": {"kind": "tag", "name": "主力", "passthrough": True, "members": []},
            "备用": {"kind": "tag", "name": "备用", "passthrough": True, "members": []},
        },
        "version": 1,
    }
    p.write_text(json.dumps(data), encoding="utf-8")
    return Registry(p, data)


def _client(monkeypatch, tmp_path):
    reg = _reg(tmp_path)
    monkeypatch.setattr(G, "REG", reg)
    monkeypatch.setattr(G, "REG_PATH", reg.path)
    return TestClient(G.app)


def test_rename_group_updates_models(monkeypatch, tmp_path):
    c = _client(monkeypatch, tmp_path)
    r = c.post("/api/ui/registry", json={"op": "rename-group", "name": "主力", "to": "主用"})
    assert r.status_code == 200, (r.status_code, r.text)
    teams = G.REG.data["teams"]
    assert "主用" in teams and "主力" not in teams
    assert teams["主用"]["name"] == "主用"
    assert G.REG.data["models"]["m1"]["group"] == "主用"
    assert G.REG.data["models"]["m2"]["group"] == "主用"
    assert G.REG.data["models"]["m3"]["group"] == "备用"
    for bak in tmp_path.glob("registry.json.bak-*"):
        bak.unlink(missing_ok=True)


def test_rename_group_guard(monkeypatch, tmp_path):
    c = _client(monkeypatch, tmp_path)
    assert c.post("/api/ui/registry", json={"op": "rename-group", "name": "不存在", "to": "x"}).status_code == 404
    assert c.post("/api/ui/registry", json={"op": "rename-group", "name": "主力", "to": "备用"}).status_code == 409
    assert c.post("/api/ui/registry", json={"op": "rename-group", "name": "主力", "to": "非法 名字!"}).status_code == 400
    for bak in tmp_path.glob("registry.json.bak-*"):
        bak.unlink(missing_ok=True)


def test_clone_group_definition_only(monkeypatch, tmp_path):
    c = _client(monkeypatch, tmp_path)
    r = c.post("/api/ui/registry", json={"op": "clone-group", "name": "主力", "to": "主力副本"})
    assert r.status_code == 200, (r.status_code, r.text)
    assert "主力副本" in G.REG.data["teams"]
    assert G.REG.data["teams"]["主力"]["name"] == "主力"  # 原组不变
    assert G.REG.data["models"]["m1"]["group"] == "主力"  # 不复制成员归属
    for bak in tmp_path.glob("registry.json.bak-*"):
        bak.unlink(missing_ok=True)


def test_clone_group_with_members(monkeypatch, tmp_path):
    c = _client(monkeypatch, tmp_path)
    r = c.post("/api/ui/registry", json={"op": "clone-group", "name": "主力", "to": "主力副本2", "copy_members": True})
    assert r.status_code == 200, (r.status_code, r.text)
    assert G.REG.data["models"]["m1"]["group"] == "主力副本2"
    assert G.REG.data["models"]["m2"]["group"] == "主力副本2"
    assert G.REG.data["models"]["m3"]["group"] == "备用"  # 别组不动
    for bak in tmp_path.glob("registry.json.bak-*"):
        bak.unlink(missing_ok=True)
