"""P0 安全/性能修复回归：非阻塞 proc.wait / key_path 白名单 / Host 校验。"""
import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway import gateway as gw


class _Req:
    def __init__(self, d):
        self._d = d

    async def json(self):
        return self._d


# --------------------------------------------------------------------------- #
# P0-1: ui_action stop 不再同步阻塞事件循环
# --------------------------------------------------------------------------- #
def test_action_stop_does_not_block_event_loop(monkeypatch):
    class SlowProc:
        pid = 12345

        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            time.sleep(0.4)
            return 0

        def kill(self):
            self.killed = True

    be = gw.Backend("dummy", {"backend": "llama"})
    proc = SlowProc()
    be.proc = proc
    monkeypatch.setattr(gw, "BACKENDS", {"dummy": be})

    async def run():
        ticks = 0
        done = False

        async def ticker():
            nonlocal ticks
            while not done:
                await asyncio.sleep(0.02)
                ticks += 1

        t = asyncio.create_task(ticker())
        out = await gw.ui_action(_Req({"action": "stop", "name": "dummy"}))
        done = True
        await t
        return ticks, out

    ticks, out = asyncio.run(run())
    assert out["ok"] is True and out["action"] == "stop"
    assert proc.terminated is True
    assert be.proc is None
    assert ticks >= 5, f"stop 期间事件循环被阻塞（只跑了 {ticks} 个 tick）"


# --------------------------------------------------------------------------- #
# P0-2: key_path 白名单（任意文件读 + 外发）
# --------------------------------------------------------------------------- #
def test_secret_path_allowed_whitelist(tmp_path, monkeypatch):
    assert gw._secret_path_allowed("~/.secrets/foo")
    assert gw._secret_path_allowed("~/.config/neko-olmr/keys/a")
    assert not gw._secret_path_allowed("/etc/shadow")
    assert not gw._secret_path_allowed("~/.ssh/id_rsa")
    assert not gw._secret_path_allowed("~/.secrets/../.bashrc")
    assert not gw._secret_path_allowed("")
    assert not gw._secret_path_allowed(None)

    # symlink 逃逸出白名单根必须被拒
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET")
    link = root / "link"
    link.symlink_to(outside)
    monkeypatch.setattr("gateway.gateway._SECRET_PATH_ROOTS", (str(root),))
    assert gw._secret_path_allowed(str(root / "ok"))
    assert not gw._secret_path_allowed(str(link))


def test_key_path_error_semicolon_parts():
    assert gw._key_path_error("~/.secrets/a;~/.secrets/b") is None
    err = gw._key_path_error("~/.secrets/a;/etc/passwd")
    assert err and "key_path" in err and "不允许" in err


def test_load_api_keys_skips_outside_whitelist(tmp_path, monkeypatch):
    outside = tmp_path / "outside-key"
    outside.write_text("TOPSECRET")
    assert gw._load_api_keys(str(outside)) == []
    # 白名单内路径可正常读取
    secret = tmp_path / "inside-key"
    secret.write_text("OKKEY")
    monkeypatch.setattr("gateway.gateway._SECRET_PATH_ROOTS", (str(tmp_path),))
    assert gw._load_api_keys(str(secret)) == ["OKKEY"]


def test_registry_key_paths_all_in_whitelist():
    reg_path = Path(__file__).resolve().parents[1] / "gateway" / "registry.json"
    data = json.loads(reg_path.read_text(encoding="utf-8"))
    bad = []

    def walk(o, p=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "key_path" and v and gw._key_path_error(v) is not None:
                    bad.append((f"{p}.{k}", v))
                else:
                    walk(v, f"{p}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{p}[{i}]")

    walk(data)
    assert not bad, bad


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from gateway.registry import Registry

    data = {"providers": {"p": {
        "backend": "online", "base_url": "http://127.0.0.1:9/v1",
        "key_path": "~/.secrets/a",
        "models": {"m1": {"kind": "text"}},
    }}}
    r = Registry(tmp_path / "registry.json", data)
    monkeypatch.setattr(gw, "REG", r)
    monkeypatch.setattr(gw, "REG_PATH", tmp_path / "registry.json")
    monkeypatch.setattr(gw, "_registry_save", lambda: None)
    return r


def test_keys_test_op_rejects_outside_path(reg):
    out = asyncio.run(gw.ui_keys_op(_Req({
        "op": "test", "provider": "p", "key_path": "/etc/shadow",
    })))
    assert out.status_code == 400
    err = json.loads(out.body.decode())["error"]
    assert "key_path" in err and "不允许" in err


def test_keys_add_account_rejects_outside_path(reg):
    out = asyncio.run(gw.ui_keys_op(_Req({
        "op": "add-account", "provider": "p", "name": "X", "key_path": "/etc/passwd",
    })))
    assert out.status_code == 400
    err = json.loads(out.body.decode())["error"]
    assert "key_path" in err


def test_provider_save_rejects_outside_key_path(reg):
    out = asyncio.run(gw.ui_providers_edit(_Req({
        "op": "update", "name": "p", "cfg": {"key_path": "/etc/shadow"},
    })))
    assert out.status_code == 400
    assert "key_path" in json.loads(out.body.decode())["error"]

    out2 = asyncio.run(gw.ui_providers_edit(_Req({
        "op": "update", "name": "p",
        "cfg": {"accounts": [{"name": "x", "key_path": "~/.secrets/../.ssh/id_rsa"}]},
    })))
    assert out2.status_code == 400


def test_model_save_rejects_outside_key_path(reg):
    out = asyncio.run(gw.ui_registry_edit(_Req({
        "op": "add-model", "name": "evil-model",
        "cfg": {"backend": "online", "base_url": "http://x/v1", "key_path": "/etc/shadow"},
    })))
    assert out.status_code == 400
    assert "key_path" in json.loads(out.body.decode())["error"]


# --------------------------------------------------------------------------- #
# P0-3: Host 白名单中间件
# --------------------------------------------------------------------------- #
def test_host_check_accepts_default_hosts_and_ports():
    c = TestClient(gw.app)
    assert c.get("/health").status_code == 200
    assert c.get("/health", headers={"Host": "127.0.0.1:8100"}).status_code == 200
    assert c.get("/health", headers={"Host": "localhost:8100"}).status_code == 200
    assert c.get("/health", headers={"Host": "[::1]:8100"}).status_code == 200


def test_host_check_rejects_forged_host():
    c = TestClient(gw.app)
    r = c.get("/health", headers={"Host": "evil.com"})
    assert r.status_code == 403
    assert "error" in r.json()


def test_host_check_rejects_missing_host():
    from starlette.requests import Request

    scope = {
        "type": "http", "method": "GET", "path": "/health", "headers": [],
        "query_string": b"", "scheme": "http",
        "server": ("127.0.0.1", 8100), "client": ("127.0.0.1", 1234),
        "http_version": "1.1",
    }
    resp = asyncio.run(gw._host_check(Request(scope), lambda r: None))
    assert resp.status_code == 403


def test_host_check_env_extends_whitelist(monkeypatch):
    c = TestClient(gw.app)
    assert c.get("/health", headers={"Host": "myhost.local"}).status_code == 403
    monkeypatch.setenv("NEKO_ALLOWED_HOSTS", "myhost.local")
    assert c.get("/health", headers={"Host": "myhost.local"}).status_code == 200
    assert c.get("/health", headers={"Host": "myhost.local:8100"}).status_code == 200
    assert c.get("/health", headers={"Host": "evil.com"}).status_code == 403
