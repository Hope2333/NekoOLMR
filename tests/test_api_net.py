#!/usr/bin/env python3
"""gateway /api/net/* 五个网络运维端点测试（todo 9）。

用 fastapi.testclient.TestClient 驱动 gateway.app，并把模块级单例
``gateway.gateway.netlayer`` 替换为 FakeNetLayer——绝不触碰真实 mihomo 进程/EC/出口。

分治断言（R1 裁决固化）：
- available=True  → 5 端点正常形状；
- available=False → GET(status/nodes) 200 + body 含 ``available: false``；
                    POST(switch/refresh/ip) 503 + 可操作中文提示；
- netctl 抛异常    → 同上分治（GET 降级形态、POST 503 提示），绝不 5xx 崩。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw


# --------------------------------------------------------------------------- #
# Fake NetLayer（接口对齐 gateway.netctl.NetLayer 模块级单例）
# --------------------------------------------------------------------------- #


class FakeNetLayer:
    def __init__(
        self,
        available: bool = True,
        disabled: bool = False,
        *,
        raise_in: set[str] | None = None,
    ) -> None:
        self.available = available
        self.disabled = disabled
        self._raise_in = raise_in or set()

    def _maybe_raise(self, method: str) -> None:
        if method in self._raise_in:
            raise RuntimeError(f"fake boom: {method}")

    def status(self) -> dict[str, Any]:
        self._maybe_raise("status")
        return {
            "available": self.available,
            "disabled": self.disabled,
            "restarts": 0,
            "reason": "" if self.available else "mihomo 未运行",
            "state_dir": "/tmp/net-fake",
            "pid": 4242 if self.available else None,
        }

    def nodes(self) -> dict[str, Any]:
        self._maybe_raise("nodes")
        if not self.available:
            return {"error": "mihomo 未运行", "proxies": {}, "nodes": []}
        return {
            "proxies": {
                "node-a": {
                    "type": "Shadowsocks",
                    "alive": True,
                    "history": [{"delay": 120}],
                    "extra": {"g1": {"alive": True, "history": [{"delay": 80}]}},
                },
                "node-b": {"type": "vmess", "alive": False, "history": []},
            },
            "nodes": ["node-a", "node-b"],
            "source": "fake-sub.yaml",
        }

    async def switch(self, group: str | None, node: str) -> dict[str, Any]:
        self._maybe_raise("switch")
        if node == "boom":
            return {"ok": False, "error": "ec 401"}
        return {"ok": True, "group": group, "node": node}

    async def refresh(self, source: str | None = None) -> dict[str, Any]:
        self._maybe_raise("refresh")
        return {"ok": True, "path": "/tmp/net-fake/subs/x.yaml", "nodes": 33, "source": source}

    def egress_ip(self) -> dict[str, Any]:
        self._maybe_raise("egress_ip")
        if not self.available:
            return {"error": "network layer disabled"}
        return {
            "binding": "main",
            "ip": "193.176.84.9",
            "country": "Netherlands",
            "country_code": "NL",
            "latency_ms": 210,
        }

    async def ensure_running(self) -> dict[str, Any]:  # lifespan 兜底；disabled 下不会被调
        return {"available": self.available}

    async def shutdown(self) -> None:  # noqa: D401 - 测试 fake
        return None


def _install(fake: FakeNetLayer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gw, "netlayer", fake)
    monkeypatch.setenv("NEKO_NET_DISABLED", "1")  # 让 lifespan 走 shutdown 侧的 disabled 短路


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    _install(FakeNetLayer(available=True), monkeypatch)
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture()
def client_down(monkeypatch: pytest.MonkeyPatch):
    _install(FakeNetLayer(available=False), monkeypatch)
    with TestClient(gw.app) as c:
        yield c


@pytest.fixture()
def client_boom(monkeypatch: pytest.MonkeyPatch):
    _install(
        FakeNetLayer(available=True, raise_in={"status", "nodes", "switch", "refresh", "egress_ip"}),
        monkeypatch,
    )
    with TestClient(gw.app) as c:
        yield c


# --------------------------------------------------------------------------- #
# 1. happy path（available=True）
# --------------------------------------------------------------------------- #


def test_status_happy(client: TestClient) -> None:
    r = client.get("/api/net/status")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["running"] is True
    assert body["pid"] == 4242
    assert body["mixed_port"] == 7890
    assert body["ec_url"] == "http://127.0.0.1:9090"
    assert body["nodes"] == {"total": 2, "alive": 1, "selected": ""}
    assert body["egress"] == {"ip": "193.176.84.9", "country": "Netherlands", "ms": 210}
    assert isinstance(body["updated_at"], str) and body["updated_at"]


def test_nodes_happy(client: TestClient) -> None:
    r = client.get("/api/net/nodes")
    assert r.status_code == 200
    rows = r.json()
    assert isinstance(rows, list) and len(rows) == 2
    a = next(x for x in rows if x["name"] == "node-a")
    assert a == {
        "name": "node-a",
        "type": "Shadowsocks",
        "alive": True,
        "delay_ms": 80,  # group 内 delay 优先于节点 history delay
        "selected": False,
        "group": "",
        "budget_until": None,
    }
    b = next(x for x in rows if x["name"] == "node-b")
    assert b["alive"] is False and b["delay_ms"] == 0


def test_switch_happy(client: TestClient) -> None:
    r = client.post("/api/net/switch", json={"group": "proxy", "node": "node-a"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["node"] == "node-a" and body["group"] == "proxy"


def test_refresh_happy(client: TestClient) -> None:
    r = client.post("/api/net/refresh", json={"source": "fake-sub.yaml"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["total"] == 33
    assert body["alive"] == 33
    assert body["config_path"] == "/tmp/net-fake/subs/x.yaml"
    assert body["reload"] == "proxy"


def test_ip_happy(client: TestClient) -> None:
    r = client.post("/api/net/ip", headers={"Content-Type": "application/json"})
    assert r.status_code == 200
    body = r.json()
    assert body == {"ip": "193.176.84.9", "country": "Netherlands", "ms": 210}


# --------------------------------------------------------------------------- #
# 2. available=False 分治（R1 固化：GET 200+available:false；POST 503+中文提示）
# --------------------------------------------------------------------------- #


def test_status_down(client_down: TestClient) -> None:
    r = client_down.get("/api/net/status")
    assert r.status_code == 200
    assert r.json()["available"] is False


def test_nodes_down(client_down: TestClient) -> None:
    r = client_down.get("/api/net/nodes")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is False and body["nodes"] == []


@pytest.mark.parametrize("path,payload", [
    ("/api/net/switch", {"node": "node-a"}),
    ("/api/net/refresh", {}),
    ("/api/net/ip", None),
])
def test_post_down_503(client_down: TestClient, path: str, payload: dict | None) -> None:
    r = client_down.post(path, json=payload) if payload is not None else client_down.post(path, headers={"Content-Type": "application/json"})
    assert r.status_code == 503
    text = r.text
    assert "网络层不可用" in text
    assert ("mihomo" in text or "NEKO_NET_DISABLED" in text)


# --------------------------------------------------------------------------- #
# 3. netctl 抛异常 → 同上分治，绝不 5xx 崩
# --------------------------------------------------------------------------- #


def test_status_boom_degrades(client_boom: TestClient) -> None:
    r = client_boom.get("/api/net/status")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is False
    assert body["egress"] == {"ip": "", "country": "", "ms": 0}


def test_nodes_boom_degrades(client_boom: TestClient) -> None:
    r = client_boom.get("/api/net/nodes")
    assert r.status_code == 200
    assert r.json()["available"] is False


@pytest.mark.parametrize("path,payload", [
    ("/api/net/switch", {"node": "node-a"}),
    ("/api/net/refresh", {}),
])
def test_post_boom_503(client_boom: TestClient, path: str, payload: dict) -> None:
    r = client_boom.post(path, json=payload)
    assert r.status_code == 503
    assert "网络层" in r.text


def test_ip_boom_503(client_boom: TestClient) -> None:
    r = client_boom.post("/api/net/ip", headers={"Content-Type": "application/json"})
    assert r.status_code == 503
    assert "网络层" in r.text


# --------------------------------------------------------------------------- #
# contract-drift（只读端点，todo 16）——不触碰 netlayer，fake 上游 /models 取数
# --------------------------------------------------------------------------- #


class _FakeOnlineBackend:
    """最小 online 后端桩：只暴露 _fetch_upstream_models 依赖的 online 标志。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.online = True


def _install_drift(
    monkeypatch: pytest.MonkeyPatch,
    backends: dict[str, Any],
    fetcher: Any,
) -> None:
    monkeypatch.setattr(gw, "BACKENDS", backends)
    monkeypatch.setattr(gw, "_fetch_upstream_models", fetcher)


@pytest.fixture()
def drift_client(monkeypatch: pytest.MonkeyPatch):
    _install(FakeNetLayer(available=True), monkeypatch)
    with TestClient(gw.app) as c:
        yield c


def test_contract_drift_extra_and_missing(drift_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """declared ⊂ actual → extra；declared ⊄ actual → missing。整体 200。"""
    backends = {"be-a": _FakeOnlineBackend("be-a")}
    monkeypatch.setattr(
        gw,
        "MODELS",
        {"be-a": {"backend": "online", "upstream_model": "up-a"}},
    )

    async def fake_fetch(backend: Any) -> list[str]:
        return ["up-a", "up-extra"]

    _install_drift(monkeypatch, backends, fake_fetch)
    r = drift_client.get("/api/net/contract-drift")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1
    entry = body[0]
    assert entry["backend"] == "be-a"
    assert entry["declared"] == ["up-a"]
    assert entry["actual"] == ["up-a", "up-extra"]
    assert entry["missing"] == []
    assert entry["extra"] == ["up-extra"]
    assert "checked_at" in entry
    assert "error" not in entry


def test_contract_drift_backend_error_no_throw(drift_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """上游取数抛异常 → 该项记 error，不抛，整体仍 200。"""
    backends = {
        "good": _FakeOnlineBackend("good"),
        "bad": _FakeOnlineBackend("bad"),
    }
    monkeypatch.setattr(
        gw,
        "MODELS",
        {
            "good": {"backend": "online", "upstream_model": "up-good"},
            "bad": {"backend": "online", "upstream_model": "up-bad"},
        },
    )

    async def fake_fetch(backend: Any) -> list[str]:
        if backend.name == "bad":
            raise ValueError("上游 /models 返回 503")
        return ["up-good"]

    _install_drift(monkeypatch, backends, fake_fetch)
    r = drift_client.get("/api/net/contract-drift")
    assert r.status_code == 200
    body = {e["backend"]: e for e in r.json()}
    assert body["good"]["extra"] == []
    assert "error" not in body["good"]
    assert "error" in body["bad"]
    assert "503" in body["bad"]["error"]
    assert "actual" not in body["bad"]


def test_contract_drift_readonly_no_online(drift_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """无 online 后端 → 空列表；端点纯只读（不改 BACKENDS/MODELS）。"""
    monkeypatch.setattr(gw, "BACKENDS", {"local": _FakeOnlineBackend("local")})
    off = _FakeOnlineBackend("local")
    off.online = False
    monkeypatch.setattr(gw, "BACKENDS", {"local": off})
    monkeypatch.setattr(gw, "MODELS", {"local": {"backend": "static"}})
    before_backends = dict(gw.BACKENDS)
    r = drift_client.get("/api/net/contract-drift")
    assert r.status_code == 200
    assert r.json() == []
    assert dict(gw.BACKENDS) == before_backends

# --------------------------------------------------------------------------- #
# 审计 R4#8：请求体上限 middleware
# --------------------------------------------------------------------------- #


def test_body_size_cap_413(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """content-length 超上限 → 413，不再进入路由解析。"""
    monkeypatch.setattr(gw, "_MAX_BODY_BYTES", 16)
    r = client.post(
        "/api/net/bindings",
        content=b'{"name":"a-very-long-binding-name"}',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413
    assert "上限" in r.json()["error"]
