"""API 钥匙页：清单 / 添加帐号 / 删除保护 / 上游测试"""
import asyncio

import pytest

from gateway import gateway as gw


class FakeReq:
    def __init__(self, d):
        self._d = d

    async def json(self):
        return self._d


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from gateway.registry import Registry

    data = {"providers": {"p-agnes": {
        "backend": "online", "base_url": "http://127.0.0.1:9/v1", "key_path": "~/.secrets/a",
        "accounts": [{"name": "主", "key_path": "~/.secrets/a"}, {"name": "B", "key_path": "~/.secrets/b"}],
        "models": {"m1": {"kind": "text"}},
    }}}
    r = Registry(tmp_path / "registry.json", data)
    monkeypatch.setattr(gw, "REG", r)
    monkeypatch.setattr(gw, "REG_PATH", tmp_path / "registry.json")
    monkeypatch.setattr(gw, "_registry_save", lambda: None)  # save 的 v2 re-split 会重建 providers；本测只验 op 逻辑
    monkeypatch.setattr("gateway.gateway._SECRET_PATH_ROOTS", gw._SECRET_PATH_ROOTS + (str(tmp_path),))
    return r


def test_keys_view_lists_accounts(reg):
    keys = gw._keys_view()["keys"]
    assert [(k["provider"], k["account"]) for k in keys] == [("p-agnes", "主"), ("p-agnes", "B")]
    assert all(k["models"] == 1 and k["exists"] is False for k in keys)


def test_add_and_duplicate_account(reg):
    out = asyncio.run(gw.ui_keys_op(FakeReq({"op": "add-account", "provider": "p-agnes", "name": "C", "key_path": "~/.secrets/c"})))
    assert out["ok"] is True
    assert len([a for a in reg.data["providers"]["p-agnes"]["accounts"]]) == 3
    dup = asyncio.run(gw.ui_keys_op(FakeReq({"op": "add-account", "provider": "p-agnes", "name": "C", "key_path": "~/.secrets/c"})))
    assert dup.status_code == 409


def test_remove_last_account_refused(reg):
    for _ in range(2):
        asyncio.run(gw.ui_keys_op(FakeReq({"op": "remove-account", "provider": "p-agnes", "name": "B"})))
        asyncio.run(gw.ui_keys_op(FakeReq({"op": "remove-account", "provider": "p-agnes", "name": "主"})))
    last = asyncio.run(gw.ui_keys_op(FakeReq({"op": "remove-account", "provider": "p-agnes", "name": "主"})))
    assert last.status_code == 409


def test_test_op_missing_key_file_400(reg):
    out = asyncio.run(gw.ui_keys_op(FakeReq({"op": "test", "provider": "p-agnes", "account": "主"})))
    assert out.status_code == 400


def test_test_op_upstream_refused_ok_false(reg, tmp_path, monkeypatch):
    kf = tmp_path / "k.txt"; kf.write_text("K")
    reg.data["providers"]["p-agnes"]["key_path"] = str(kf)
    # 新安全闸拒绝回环 base_url；此处用公网域名 + 假的 AsyncClient 保留「上游拒连」路径覆盖
    reg.data["providers"]["p-agnes"]["base_url"] = "https://api.example.com/v1"

    class BoomClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, *a, **kw):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(gw.httpx, "AsyncClient", BoomClient)
    out = asyncio.run(gw.ui_keys_op(FakeReq({"op": "test", "provider": "p-agnes", "account": "主", "key_path": str(kf)})))
    assert out["ok"] is False and ("error" in out or out.get("status"))
