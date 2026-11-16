"""持续替补池：每 delay 增派一路，最多 cap 路；首个成功撤销其余。"""
import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway.gateway as gw  # noqa: E402


def _resp(code: int) -> httpx.Response:
    return httpx.Response(code, content=b"{}", headers={"content-type": "application/json"})


class FakeClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


def test_post_pool_replaces_failures_until_success(monkeypatch):
    calls = {"n": 0}

    async def fake_post(backend, path, payload, absolute=False):
        calls["n"] += 1
        return _resp(429) if calls["n"] < 3 else _resp(200)

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    resp, launched = asyncio.run(
        gw._hedge_post_json(None, "/x", {}, 4, 0.01, max_wall_s=5, max_launches=10)
    )
    assert resp is not None and resp.status_code == 200
    assert launched >= 3, launched
    assert calls["n"] >= 3


def test_post_pool_respects_launch_cap(monkeypatch):
    async def fake_post(backend, path, payload, absolute=False):
        return _resp(429)

    monkeypatch.setattr(gw, "_upstream_post", fake_post)
    resp, launched = asyncio.run(
        gw._hedge_post_json(None, "/x", {}, 3, 0.001, max_wall_s=5, max_launches=4)
    )
    assert resp is not None and resp.status_code == 429
    assert launched == 4


def test_stream_pool_first_success_wins(monkeypatch):
    calls = {"n": 0}
    clients = []

    async def fake_open(backend, path, payload):
        calls["n"] += 1
        client = FakeClient()
        clients.append(client)
        if calls["n"] < 2:
            return client, _resp(429)
        return client, _resp(200)

    monkeypatch.setattr(gw, "_upstream_open_stream", fake_open)
    client, resp, launched = asyncio.run(
        gw._hedge_open_stream(None, "/x", {}, 4, 0.01, max_wall_s=5, max_launches=10)
    )
    assert client is not None and resp is not None and resp.status_code == 200
    assert launched >= 2
    assert clients[0].closed is True       # 失败的那一路已关闭
