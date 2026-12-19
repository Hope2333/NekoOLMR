"""多 API Key + 别名路由 + 组管理回归（tmp 隔离）。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as G  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(autouse=True)
def _allow_tmp_keys(tmp_path, monkeypatch):
    """本测试用 tmp_path 下的临时 key 文件；把 tmp 加入白名单根。"""
    monkeypatch.setattr(G, "_SECRET_PATH_ROOTS", G._SECRET_PATH_ROOTS + (str(tmp_path),))


def test_multikey_parse(tmp_path):
    a = tmp_path / "a"; a.write_text("key-A\n")
    b = tmp_path / "b"; b.write_text("key-B\n")
    c = tmp_path / "c"; c.write_text("key-C\n")
    keys = G._load_api_keys(f"{a};{b};{c}")
    assert keys == ["key-A", "key-B", "key-C"], keys
    # 去重 + 跳过空/不存在
    keys2 = G._load_api_keys(f"{a};{a};{tmp_path}/missing;{c}")
    assert keys2 == ["key-A", "key-C"], keys2
    assert G._load_api_key(str(a)) == "key-A"


def test_backend_key_rotation(tmp_path):
    a = tmp_path / "a"; a.write_text("key-A")
    b = tmp_path / "b"; b.write_text("key-B")
    be = G.Backend("be", {"backend": "online", "key_path": f"{a};{b}"})
    assert be.api_key() == "key-A"
    assert be.headers().get("Authorization") == "Bearer key-A"
    assert be.rotate_key() is True
    assert be.api_key() == "key-B"
    assert be.rotate_key() is True  # 回环
    assert be.api_key() == "key-A"
    assert be.key_count() == 2
    single = G.Backend("s", {"backend": "online", "key_path": str(a)})
    assert single.rotate_key() is False


def test_alias_route(monkeypatch):
    monkeypatch.setattr(G, "MODELS", {
        "real-model": {"backend": "online", "alias": ["qw", "my-gemini"]},
        "other": {"backend": "llama"},
    })
    monkeypatch.setattr(G, "ALIASES", {})
    monkeypatch.setattr(G, "REG", {"default": "real-model", "teams": {}})
    assert G.resolve("qw") == "real-model"
    assert G.resolve("MY-GEMINI") == "real-model"
    assert G.resolve("real-model") == "real-model"
    assert G.resolve("nonexistent") is None


def test_alias_invalid_type(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    c = TestClient(G.app)
    r = c.post("/api/ui/registry", json={"op": "add-model", "name": "x-alias", "cfg": {
        "backend": "online", "base_url": "https://x/v1", "key_path": "~/.secrets/a", "alias": 123,
    }})
    assert r.status_code == 400, (r.status_code, r.text)
