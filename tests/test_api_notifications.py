"""gateway /api/ui/notifications 三端点测试（todo 8）。

TestClient 驱动 gateway.app；模块级单例 gateway.gateway.NOTIFY_STORE 被
monkeypatch 成 tmp_path 上的临时 NotifyStore（同 tests/test_api_net.py 的
monkeypatch 单例模式），绝不触碰真实状态文件。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import gateway.gateway as gw
from gateway.notify import NotifyStore


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = NotifyStore(path=str(tmp_path / "notifications.jsonl"))
    monkeypatch.setattr(gw, "NOTIFY_STORE", store)
    yield TestClient(gw.app), store


def test_get_notifications_shape(client):
    c, store = client
    store.emit("upstream_error", "warn", "openai", "gpt-x", "m1")
    store.emit("upstream_error", "error", "openai", "gpt-x", "m2")
    r = c.get("/api/ui/notifications")
    assert r.status_code == 200
    data = r.json()
    assert set(data.keys()) == {"items", "unread"}
    assert data["unread"] == 2
    assert len(data["items"]) == 2
    # 最新在前 + id 与 store 一致
    assert [i["id"] for i in data["items"]] == [i["id"] for i in store.list(limit=50)]
    # limit 钳制 1..200：越界不 422
    assert c.get("/api/ui/notifications", params={"limit": 999}).status_code == 200
    r0 = c.get("/api/ui/notifications", params={"limit": 0})
    assert r0.status_code == 200
    assert len(r0.json()["items"]) == 1  # 钳到 1
    # unread=true 只回未读
    r2 = c.get("/api/ui/notifications", params={"unread": "true"})
    assert len(r2.json()["items"]) == 2


def test_read_all(client):
    c, store = client
    for i in range(3):
        store.emit("e", "warn", "p", "m", f"m{i}")
    r = c.post("/api/ui/notifications/read-all", headers={"Content-Type": "application/json"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "read": 3}
    assert c.get("/api/ui/notifications").json()["unread"] == 0
    r2 = c.post("/api/ui/notifications/read-all", headers={"Content-Type": "application/json"})
    assert r2.status_code == 200
    assert r2.json() == {"ok": True, "read": 0}  # 幂等：已全读 → 0


def test_read_unknown_id_is_200_ok_false(client):
    c, store = client
    r = c.post("/api/ui/notifications/ntf_deadbeef/read", headers={"Content-Type": "application/json"})
    assert r.status_code == 200  # 绝不 404
    assert r.json() == {"ok": False}
    # 已知 id → ok:true
    item = store.emit("e", "warn", "p", "m", "x")
    r2 = c.post(f"/api/ui/notifications/{item['id']}/read", headers={"Content-Type": "application/json"})
    assert r2.status_code == 200
    assert r2.json() == {"ok": True}


def test_unread_count_consistency(client):
    c, store = client
    items = [store.emit("e", "warn", "p", "m", f"m{i}") for i in range(3)]
    c.post(f"/api/ui/notifications/{items[0]['id']}/read", headers={"Content-Type": "application/json"})
    data = c.get("/api/ui/notifications").json()
    assert data["unread"] == 2
    assert data["unread"] == store.unread_count()  # API 与 store 口径一致
    r = c.get("/api/ui/notifications", params={"unread": "true", "limit": "10"})
    assert [i["id"] for i in r.json()["items"]] == [items[2]["id"], items[1]["id"]]
    c.post("/api/ui/notifications/read-all", headers={"Content-Type": "application/json"})
    assert c.get("/api/ui/notifications").json()["unread"] == 0
